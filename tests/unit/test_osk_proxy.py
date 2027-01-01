"""Tiszta egységtesztek az osk_proxy és a billentyűzet-elkerülés szabályaihoz."""
import os
import re
import socket
import struct
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

import _helpers  # noqa: F401
import design
import display
import osk_layout
import osk_proxy
import settings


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
        kb = display.osk_keybinds_xml(1.0, 1280, 720, 56, 44)
        root = ET.fromstring(f"<keyboard>{kb}</keyboard>")
        keys = [el.get("key") for el in root.findall("keybind")]
        self.assertEqual(keys, ["W-C-A-k", "W-C-A-j"])
        sizes = root.findall(".//action[@name='ResizeTo']")
        self.assertEqual(len(sizes), 3, "saját fejlécű, csak keretes és labwc-fejléces ablak")
        for resize in sizes:
            self.assertEqual(resize.get("width"), "1280")
            self.assertTrue(300 <= int(resize.get("height")) <= 460, resize.get("height"))

    def test_window_ends_exactly_above_the_keyboard_at_every_size(self):
        """A billentyűzet tényleges magasságáig ér: se rés, se takarás egyik méretfokozatnál sem."""
        for f, _name in settings.SIZE_STEPS:
            for w, h in ((1280, 720), (1920, 1080)):
                s = display.ui_scale(w, f)
                m = design.wm_metrics(s)
                bar, dock = m["bar"], design.dp(design.SIZE["wb_height"], s)
                root = ET.fromstring(f"<k>{display.osk_keybinds_xml(s, w, h, dock, bar)}</k>")
                bare, framed, full = (int(a.get("height")) for a in root.findall(".//action[@name='ResizeTo']"))
                b2 = 2 * m["border"]
                for kind, outer in (("saját fejlécű", bare), ("keretes", framed + b2), ("fejléces", full + bar + b2)):
                    self.assertEqual(outer + osk_layout.kb_height(h, f) + dock, h, (kind, f, w))

    def test_window_avoider_restores_only_after_the_keyboard(self):
        av = osk_proxy.WindowAvoider()
        sent = []
        av._run_wtype_key = lambda k: sent.append(k)
        orig_tp = osk_proxy.pth_toplevels
        class _FakeTop:
            def __init__(self, wins):
                self._wins = wins
            def list_windows(self):
                return self._wins
            def query_toplevel_size(self, **_kw):
                return None
            def set_window_maximized(self, w, on=True):
                sent.append((w["app_id"], on))
        try:
            # A lerakott ablak sem marad alacsony: közvetlenül, az azonosítója alapján nő vissza
            av.shrunk_app_id, av.orig_w, av.orig_h = "chromium", 1280, 621
            osk_proxy.pth_toplevels = _FakeTop([
                {"app_id": "chromium", "active": False, "minimized": True, "maximized": False}
            ])
            self.assertFalse(av.start_restore(), "a lerakott ablakra nem kell várni")
            self.assertTrue(av.restore_done_ev.wait(1))
            self.assertEqual(sent, [("chromium", True)])
            self.assertFalse(av.start_restore(), "csak egyszer")
        finally:
            osk_proxy.pth_toplevels = orig_tp

    def test_session_next_timeout_idle(self):
        import socket
        s1, s2 = socket.socketpair()
        try:
            sess = osk_proxy.SqueekboardProxySession(s1, s2, anim=None)
            self.assertIsNone(sess.next_timeout())
            sess.state = "HOLD_OPEN"
            self.assertEqual(sess.next_timeout(), 0.015)
        finally:
            s1.close()
            s2.close()


class TestOskProxyRound2Fixes(unittest.TestCase):
    @unittest.skipUnless(hasattr(socket, "AF_UNIX"), "nincs unix socket")
    def test_k2_u1_held_close_and_pool_reuse_close_fds_and_clear_buffers(self):
        import tempfile

        c_peer, c_sock = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        s_sock, s_peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        anim = osk_proxy.AnimClient("dummy-wayland")
        sess = osk_proxy.SqueekboardProxySession(c_sock, s_sock, anim)
        sess.shm_ids.add(5)
        try:
            # 1. Pool létrehozása (id=10) + buffer (id=20)
            tf1 = tempfile.TemporaryFile()
            tf2 = tempfile.TemporaryFile()
            try:
                p1 = osk_proxy.wl_msg(5, osk_proxy.WL_SHM_CREATE_POOL, struct.pack("<Ii", 10, 4096))
                b1 = osk_proxy.wl_msg(10, osk_proxy.WL_SHM_POOL_CREATE_BUFFER,
                                      struct.pack("<IiIIII", 20, 0, 16, 16, 64, 0))
                osk_proxy._send_wl(c_peer, p1 + b1, [tf1.fileno()])
                self.assertTrue(sess.handle_client())
                self.assertIn(10, sess.shm_pools)
                self.assertIn(20, sess.shm_buffers)
                fd1 = sess.shm_pools[10]["fd"]
                ino1 = os.fstat(fd1).st_ino
                # Szerver oldalról kiürítjük a továbbított FD-t
                _, sfds = osk_proxy._recv_wl(s_peer)
                for _fd in sfds:
                    os.close(_fd)
                open_fds_before = len(os.listdir("/proc/self/fd"))

                # 2. Azonos pool_id (10) újrahasználása → a régi dup_fd (fd1) bezáródik,
                # az open FD szám nem nő, és a pool már tf2 inode-jára mutat
                p1_reuse = osk_proxy.wl_msg(5, osk_proxy.WL_SHM_CREATE_POOL, struct.pack("<Ii", 10, 8192))
                osk_proxy._send_wl(c_peer, p1_reuse, [tf2.fileno()])
                self.assertTrue(sess.handle_client())
                _, sfds = osk_proxy._recv_wl(s_peer)
                for _fd in sfds:
                    os.close(_fd)
                fd2 = sess.shm_pools[10]["fd"]
                self.assertEqual(os.fstat(fd2).st_ino, os.fstat(tf2.fileno()).st_ino)
                self.assertNotEqual(os.fstat(fd2).st_ino, ino1)
                self.assertEqual(len(os.listdir("/proc/self/fd")), open_fds_before)

                # 3. CLOSE_WAIT_ANIM alatt érkező destroy csomagok held_close-ba kerülnek,
                # majd _flush_held_close() bezárja az FD-t és törli mindkét szótárból
                sess.state = "CLOSE_WAIT_ANIM"
                d_buf = osk_proxy.wl_msg(20, osk_proxy.WL_BUFFER_DESTROY)
                d_pool = osk_proxy.wl_msg(10, osk_proxy.WL_SHM_POOL_DESTROY)
                osk_proxy._send_wl(c_peer, d_buf + d_pool)
                self.assertTrue(sess.handle_client())
                self.assertIn(10, sess.held_close_pools)
                self.assertIn(20, sess.held_close_buffers)

                sess._flush_held_close()
                self.assertEqual(sess.shm_pools, {})
                self.assertEqual(sess.shm_buffers, {})
                self.assertEqual(sess.held_close_pools, set())
                self.assertEqual(sess.held_close_buffers, set())
                with self.assertRaises(OSError):
                    os.fstat(fd2)
            finally:
                tf1.close()
                tf2.close()
        finally:
            sess.close()
            c_peer.close()
            s_peer.close()

    @unittest.skipUnless(hasattr(socket, "AF_UNIX"), "nincs unix socket")
    def test_m4_anim_client_eof_disconnects_and_backoff_reconnects(self):
        a_sock, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        anim = osk_proxy.AnimClient("/nonexistent/pth-osk-test-wayland")
        anim.sock = a_sock
        mapped_called = []
        anim.pending_on_mapped = lambda: mapped_called.append(True)
        peer.close()  # EOF a szerver oldaláról

        self.assertFalse(anim.pump(timeout=0.1))
        self.assertIsNone(anim.sock, "EOF után a socket bezárva és None-ra állítva")
        self.assertEqual(mapped_called, [True], "függő on_mapped callback lefutott, nem ragadt be")
        self.assertFalse(anim.pump(timeout=0.0))

        # Exponenciális backoff újracsatlakozási hibánál
        self.assertFalse(anim.maybe_reconnect(now=100.0))
        self.assertAlmostEqual(anim._retry_after, 100.5)
        self.assertAlmostEqual(anim._retry_delay, 1.0)
        # Határidő előtt nem próbálkozik újra
        self.assertFalse(anim.maybe_reconnect(now=100.2))
        self.assertAlmostEqual(anim._retry_delay, 1.0)
        # Határidő után megduplázza a backoffot
        self.assertFalse(anim.maybe_reconnect(now=100.6))
        self.assertAlmostEqual(anim._retry_after, 101.6)
        self.assertAlmostEqual(anim._retry_delay, 2.0)

    def test_ko12_fast_close_cancels_90ms_open_retry(self):
        import threading
        import time

        av = osk_proxy.WindowAvoider()
        sent = []
        first_k = threading.Event()

        def fake_wtype(k):
            sent.append(k)
            if k == "k":
                first_k.set()

        av._run_wtype_key = fake_wtype
        orig_tp = osk_proxy.pth_toplevels
        orig_sp = osk_proxy.splitter_running

        class _FakeTop:
            def __init__(self):
                self.maximized = True
                self.h = 621

            def list_windows(self):
                return [{"app_id": "chromium", "active": True, "minimized": False,
                         "fullscreen": False, "maximized": self.maximized}]

            def active_window(self, wins):
                return wins[0] if wins else None

            def is_android_app_id(self, aid):
                return False

            def query_toplevel_size(self, app_id=None, timeout=0.2):
                return (1280, self.h)

            def set_window_maximized(self, _w):
                sent.append("max")

        ft = _FakeTop()
        try:
            osk_proxy.pth_toplevels = ft
            osk_proxy.splitter_running = lambda: False
            av.on_osk_opened()
            self.assertTrue(first_k.wait(timeout=1.0), "első 'k' elküldve")
            # Gyors bezárás (<90 ms): a window már nem maximized (zsugorított)
            ft.maximized = False
            ft.h = 280
            self.assertTrue(av.start_restore())
            time.sleep(0.18)  # hosszabb, mint a 90 ms-os újrapróbálkozás
            self.assertEqual(sent.count("k"), 1, f"nem szabad másodszor 'k'-t küldeni restore után: {sent}")
            self.assertIn("max", sent)
        finally:
            av.cancel_open()
            osk_proxy.pth_toplevels = orig_tp
            osk_proxy.splitter_running = orig_sp

    def test_ko2_ds_keep_above_keyboard_retains_all_entry_callbacks(self):
        import gc
        import types

        idle_q = []

        class _FakeBox:
            def __init__(self, **_kw):
                self.children = []
                self.size_req = None

            def append(self, ch):
                self.children.append(ch)

            def get_last_child(self):
                return self.children[-1] if self.children else None

            def reorder_child_after(self, ch, _after):
                if ch in self.children:
                    self.children.remove(ch)
                self.children.append(ch)

            def set_size_request(self, w, h):
                self.size_req = (w, h)

        class _FakeFocus:
            def connect(self, *_a):
                pass

        class _FakeAdj:
            def __init__(self):
                self.val = 0.0

            def get_page_size(self):
                return 720.0

            def get_value(self):
                return self.val

            def get_lower(self):
                return 0.0

            def set_value(self, v):
                self.val = v

        class _FakeEntry:
            def __init__(self, y):
                self.focused = False
                self.y = y

            def get_mapped(self):
                return True

            def has_focus(self):
                return self.focused

            def get_focus_child(self):
                return None

            def get_root(self):
                return types.SimpleNamespace(get_height=lambda: 720)

            def compute_bounds(self, _c):
                return True, types.SimpleNamespace(get_y=lambda: self.y, get_height=lambda: 40)

            def add_controller(self, _fc):
                pass

        fake_gtk = types.SimpleNamespace(Box=_FakeBox, EventControllerFocus=_FakeFocus)
        fake_glib = types.SimpleNamespace(
            idle_add=lambda fn, *a: (idle_q.append(lambda: fn(*a)), 1)[1],
            timeout_add=lambda _ms, fn, *a: 1,
        )
        ns = _helpers.load_defs(
            "ds.py",
            ["OSK_GAP", "_OSK_LISTENERS", "notify_osk_visible", "keep_above_keyboard"],
            extra={"Gtk": fake_gtk, "GLib": fake_glib, "dp": lambda x: int(x),
                   "pth_osk_layout": types.SimpleNamespace(current_height=lambda _h: 240)},
        )
        scroll = types.SimpleNamespace(get_vadjustment=lambda: _FakeAdj())
        content = _FakeBox()
        e1, e2, e3 = _FakeEntry(500), _FakeEntry(560), _FakeEntry(620)
        for e in (e1, e2, e3):
            ns["keep_above_keyboard"](scroll, content, e)

        gc.collect()
        self.assertEqual(len(content._osk_cbs), 3)
        self.assertEqual(len(ns["_OSK_LISTENERS"]), 3, "minden szövegmező callbackje megmaradt GC után is")

        # Az ELSŐ mezőre fókuszálva a D-Bus notify_osk_visible(True) tényleg megemeli a spacert
        e1.focused = True
        ns["notify_osk_visible"](True)
        for fn in idle_q:
            fn()
        self.assertIsNotNone(content._osk_spacer.size_req)
        self.assertEqual(content._osk_spacer.size_req[1], 240 + 12, "a tényleges magasság + ráhagyás")


class TestOskTapGate(unittest.TestCase):
    def test_auto_focus_blocked_then_tap_reveals_suppressed(self):
        g = osk_proxy.OskTapGate(gate_enabled=True, allow_window_s=1.2, switch_grace_s=0.35)
        g.on_window_changed("chromium:ext-1", now=10.0)
        # Ablaknyitáskor automatikus fókusz -> tiltva!
        ok, reason = g.decide_open(now=10.6)
        self.assertFalse(ok)
        self.assertEqual(reason, "auto_focus_blocked")
        self.assertTrue(g.suppressed_pending)

        # Az appot indító koppintás (türelmi időn belül) NEM számít beviteli koppintásnak
        self.assertEqual(g.on_tap(now=10.2), "ignored_switch_tap")
        self.assertTrue(g.suppressed_pending)

        # Koppintás a már fókuszban lévő mezőre -> rövid ellenőrzés után felfedi a visszatartott OSK-t!
        self.assertEqual(g.on_tap(now=11.5, has_field=True), "pending_suppressed")
        self.assertIsNotNone(g.pending_reveal_timeout(now=11.5))
        self.assertIsNone(g.resolve_pending_reveal(has_field=True, now=11.52))
        self.assertEqual(g.resolve_pending_reveal(has_field=True, now=11.57), "reveal_suppressed")
        self.assertIsNone(g.pending_reveal_timeout(now=11.57))
        self.assertFalse(g.suppressed_pending)
        self.assertTrue(g.was_open_in_this_window)

    def test_suppressed_tap_focus_loss_blocks_without_reveal(self):
        g = osk_proxy.OskTapGate(gate_enabled=True, allow_window_s=1.2, switch_grace_s=0.35, suppressed_settle_s=0.06)
        g.on_window_changed("chromium:ext-1", now=10.0)
        self.assertEqual(g.decide_open(now=10.6), (False, "auto_focus_blocked"))

        # 1. Fókuszvesztés már az érintés közben (pl. Chromium üres oldal/link down+2..5 ms) -> azonnal tiltva
        g.on_touch_down()
        self.assertEqual(g.on_tap(now=11.0, has_field=False), "ignored_focus_lost")
        self.assertIsNone(g.pending_reveal_timeout(now=11.0))
        self.assertTrue(g.suppressed_pending)
        self.assertFalse(g.was_open_in_this_window)
        # A lejárt koppintás nem szólhat egy későbbi auto-fókusznak
        self.assertFalse(g.on_late_field(now=12.3))
        self.assertEqual(g.decide_open(now=12.3, has_field=True), (False, "auto_focus_blocked"))

        # 2. Fókuszvesztés a felengedés után (pl. webapp üres rész/link up+2..18 ms, Reload up+25 ms) -> nem jelenik meg!
        g.on_touch_down()
        self.assertEqual(g.on_tap(now=14.0, has_field=True), "pending_suppressed")
        self.assertEqual(g.resolve_pending_reveal(has_field=False, now=14.07), "focus_lost")
        self.assertTrue(g.suppressed_pending)
        self.assertFalse(g.was_open_in_this_window)
        self.assertEqual(g.decide_open(now=15.3, has_field=True), (False, "auto_focus_blocked"))

        # 3. Ezután egy valódi mezőre koppintva (pl. squeekboard még nem csukta le a felületet) -> elsőre nyit!
        g.on_touch_down()
        self.assertEqual(g.on_tap(now=15.4, has_field=True), "pending_suppressed")
        self.assertEqual(g.resolve_pending_reveal(has_field=True, now=15.47), "reveal_suppressed")
        self.assertFalse(g.suppressed_pending)
        self.assertTrue(g.was_open_in_this_window)

    def test_late_field_keeps_the_tap_valid(self):
        # Hideg indulás, nehéz oldal: a megkoppintott mező csak 150 vagy 500 ms múlva kap fókuszt
        for lost_while_down in (True, False):
            for late in (0.15, 0.5):
                with self.subTest(lost_while_down=lost_while_down, late=late):
                    g = osk_proxy.OskTapGate(gate_enabled=True, allow_window_s=1.2, suppressed_settle_s=0.06)
                    g.on_window_changed("chromium:ext-1", now=10.0)
                    self.assertEqual(g.decide_open(now=10.6), (False, "auto_focus_blocked"))
                    g.on_touch_down()
                    g.on_tap(now=11.0, has_field=not lost_while_down)
                    if not lost_while_down:
                        self.assertEqual(g.resolve_pending_reveal(has_field=False, now=11.06), "focus_lost")
                    self.assertTrue(g.on_late_field(now=11.0 + late))
                    self.assertFalse(g.suppressed_pending)
                    self.assertFalse(g.on_late_field(now=11.0 + late), "egy koppintás egyszer nyit")

    def test_late_field_after_squeekboard_reopens(self):
        # A squeekboard közben bezárt, és a késő mezőre új megjelenítést kezd: az is ennek a koppintásnak szól
        g = osk_proxy.OskTapGate(gate_enabled=True, allow_window_s=1.2, suppressed_settle_s=0.06)
        g.on_window_changed("chromium:ext-1", now=10.0)
        g.decide_open(now=10.6)
        g.on_touch_down()
        g.on_tap(now=11.0, has_field=True)
        g.resolve_pending_reveal(has_field=False, now=11.06)
        g.on_osk_closed(by_focus_loss=True)
        self.assertEqual(g.decide_open(now=11.5), (True, "user_tap"))

    def test_late_field_is_not_for_someone_else(self):
        def _tapped():
            g = osk_proxy.OskTapGate(gate_enabled=True, allow_window_s=1.2, suppressed_settle_s=0.06)
            g.on_window_changed("chromium:ext-1", now=10.0)
            g.decide_open(now=10.6)
            g.on_touch_down()
            g.on_tap(now=11.0, has_field=True)
            g.resolve_pending_reveal(has_field=False, now=11.06)
            return g
        for name, step in (("új érintés", lambda g: g.on_touch_down()),
                           ("ablakváltás", lambda g: g.on_window_changed("firefox:ext-2", now=11.1)),
                           ("kézi bezárás", lambda g: g.on_manual_close(now=11.1)),
                           ("panel", lambda g: g.on_panel_open())):
            with self.subTest(name):
                g = _tapped()
                step(g)
                self.assertFalse(g.on_late_field(now=11.2))

    def test_session_reveals_on_late_field(self):
        s1, s2 = socket.socketpair()
        try:
            for late, shown in ((0.15, True), (0.5, True), (1.5, False)):
                with self.subTest(late=late):
                    gate = osk_proxy.OskTapGate(gate_enabled=True, suppressed_settle_s=0.06)
                    sess = osk_proxy.SqueekboardProxySession(s1, s2, anim=None, tap_gate=gate)
                    sess._begin_open_anim = mock.Mock()
                    sess.state = "SUPPRESSED"
                    gate.on_window_changed("chromium:ext-1", now=1.0)
                    gate.decide_open(now=1.5)
                    gate.on_touch_down()
                    gate.on_tap(now=2.0, has_field=True)
                    sess._on_input_method_event(osk_proxy.IM_EV_DEACTIVATE, now=2.01)
                    sess._on_input_method_event(osk_proxy.IM_EV_DONE, now=2.01)
                    self.assertEqual(gate.resolve_pending_reveal(has_field=sess.has_field, now=2.06), "focus_lost")
                    sess._begin_open_anim.assert_not_called()       # üres hely, link: nem villan fel
                    sess._on_input_method_event(osk_proxy.IM_EV_ACTIVATE, now=2.0 + late)
                    sess._on_input_method_event(osk_proxy.IM_EV_DONE, now=2.0 + late)
                    self.assertEqual(sess._begin_open_anim.called, shown)
        finally:
            s1.close()
            s2.close()

    def test_suppressed_tap_im_field_update_reveals_immediately(self):
        # GTK4 fókuszált Entry: az érintés alatt friss surrounding_text/content_type+done érkezik -> 0 ms késés!
        g = osk_proxy.OskTapGate(gate_enabled=True, suppressed_settle_s=0.06)
        g.on_window_changed("org.gnome.TextEditor:ext-1", now=1.0)
        self.assertEqual(g.decide_open(now=1.5), (False, "auto_focus_blocked"))
        g.on_touch_down()
        g.on_im_commit(True, field_update=True)
        self.assertEqual(g.on_tap(now=2.0, has_field=True), "reveal_suppressed")
        self.assertIsNone(g.pending_reveal_timeout(now=2.0))
        self.assertFalse(g.suppressed_pending)

    def test_session_im_commit_marks_field_update_and_focus_loss(self):
        s1, s2 = socket.socketpair()
        try:
            gate = osk_proxy.OskTapGate(gate_enabled=True, suppressed_settle_s=0.06)
            sess = osk_proxy.SqueekboardProxySession(s1, s2, anim=None, tap_gate=gate)
            sess._on_input_method_event(osk_proxy.IM_EV_ACTIVATE, now=1.0)
            sess._on_input_method_event(osk_proxy.IM_EV_DONE, now=1.0)
            self.assertTrue(sess.has_field)
            gate.on_window_changed("org.gnome.TextEditor:ext-1", now=1.0)
            self.assertEqual(gate.decide_open(now=1.5), (False, "auto_focus_blocked"))
            # Érintés közben surrounding_text + done -> azonnali felfedés
            gate.on_touch_down()
            sess._on_input_method_event(osk_proxy.IM_EV_SURROUNDING_TEXT, now=2.0)
            sess._on_input_method_event(osk_proxy.IM_EV_DONE, now=2.0)
            self.assertEqual(gate.on_tap(now=2.05, has_field=sess.has_field), "reveal_suppressed")
            # Fókuszvesztés (deactivate + done)
            sess._on_input_method_event(osk_proxy.IM_EV_DEACTIVATE, now=3.0)
            sess._on_input_method_event(osk_proxy.IM_EV_DONE, now=3.0)
            self.assertFalse(sess.has_field)
        finally:
            s1.close()
            s2.close()

    def test_typing_next_field_stays_open_and_focus_loss_resets(self):
        g = osk_proxy.OskTapGate(gate_enabled=True)
        g.on_window_changed("chromium:ext-1", now=1.0)
        self.assertEqual(g.on_tap(now=2.0), "armed")
        ok, reason = g.decide_open(now=2.2)
        self.assertTrue(ok)
        self.assertEqual(reason, "user_tap")
        # Gépelés közben fókusz átugrik felhasználónévről jelszóra -> fent marad!
        ok2, reason2 = g.decide_open(now=8.0)
        self.assertTrue(ok2)
        self.assertEqual(reason2, "typing_next_field")
        # Fókuszvesztés (nem beviteli helyre koppintás) után újra tiltva lesz
        g.on_osk_closed(by_focus_loss=True)
        ok3, reason3 = g.decide_open(now=9.0)
        self.assertFalse(ok3)
        self.assertEqual(reason3, "auto_focus_blocked")

    def test_manual_toggle_close_and_open_and_fail_open(self):
        g = osk_proxy.OskTapGate(gate_enabled=True)
        g.on_window_changed("org.gnome.Calculator:ext-c", now=1.0)
        # Nyitott OSK manuális bezárása -> zárva marad a következő koppintásig
        self.assertEqual(g.on_manual_toggle(is_shown=True, is_suppressed=False), "hide")
        g.on_osk_closed(by_focus_loss=False)
        ok, reason = g.decide_open(now=3.0)
        self.assertFalse(ok)
        self.assertEqual(reason, "manual_closed")
        # Manuális megnyitás visszatartott mezőnél -> azonnal felfedi
        self.assertEqual(g.on_manual_toggle(is_shown=False, is_suppressed=True), "reveal_suppressed")
        # Android és fail-open mindig átenged
        g_off = osk_proxy.OskTapGate(gate_enabled=False)
        self.assertEqual(g_off.decide_open(now=1.0), (True, "fail_open"))
        self.assertEqual(g.decide_open(now=1.0, is_android=True), (True, "android"))
        # Launcher saját tap_only_entry mezője
        g.on_window_changed("io.pi5touchhome.Launcher", now=5.0)
        g.on_launcher_allow(True)
        self.assertEqual(g.decide_open(now=5.1, is_launcher=True), (True, "launcher_tap"))

    def test_input_caps_parse_and_nullify_attach(self):
        # Valódi G2Touch Multi-Touch capability sor a Pi-ről
        self.assertTrue(osk_proxy.has_touch_or_pointer_cap("400 0 0 0 0 0"))
        # pwr_button (KEY_POWER = bit 116) -> hamis!
        self.assertFalse(osk_proxy.has_touch_or_pointer_cap("10000000000000 0"))
        self.assertFalse(osk_proxy.has_touch_or_pointer_cap("0"))
        # input_event bináris feldolgozás
        raw = struct.pack(osk_proxy.INPUT_EVENT_FMT, 123, 456, osk_proxy.EV_KEY, osk_proxy.BTN_TOUCH, 0)
        self.assertEqual(osk_proxy.parse_input_events(raw), [(osk_proxy.EV_KEY, osk_proxy.BTN_TOUCH, 0)])
        # nullify_surface_attach: buf_id 0 lesz, hossz változatlan
        att = osk_proxy.wl_msg(37, osk_proxy.WL_SURFACE_ATTACH, struct.pack("<Iii", 99, 0, 0))
        patched = osk_proxy.nullify_surface_attach(att)
        self.assertEqual(len(patched), len(att))
        self.assertEqual(struct.unpack_from("<I", patched, 8)[0], 0)

    def test_bar_touch_ignored_and_first_toggle_opens(self):
        tr = osk_proxy.TouchGestureTracker(x_range=(0, 1920), y_range=(0, 1080))
        # Alsó sávra eső érintés (y=1050 -> ~700px >= 720-56=664px)
        self.assertIsNone(tr.feed(osk_proxy.EV_ABS, osk_proxy.ABS_MT_POSITION_X, 960, now=1.0))
        self.assertIsNone(tr.feed(osk_proxy.EV_ABS, osk_proxy.ABS_MT_POSITION_Y, 1050, now=1.0))
        self.assertEqual(tr.feed(osk_proxy.EV_KEY, osk_proxy.BTN_TOUCH, 1, now=1.0), ("down", None))
        self.assertEqual(
            tr.feed(osk_proxy.EV_KEY, osk_proxy.BTN_TOUCH, 0, now=1.08, screen_w=1280, screen_h=720, bar_h=56),
            ("ignore", "ignored_bar"),
        )
        # Rejtett mezőnél az első sávgombnyomás villanás nélkül felfedi
        g = osk_proxy.OskTapGate(gate_enabled=True)
        g.on_window_changed("chromium:ext-1", now=0.0)
        self.assertEqual(g.decide_open(now=0.5), (False, "auto_focus_blocked"))
        self.assertEqual(g.on_manual_toggle(is_shown=False, is_suppressed=True, now=1.1), "reveal_suppressed")

    def test_drag_long_press_and_osk_surface_ignored(self):
        tr = osk_proxy.TouchGestureTracker(x_range=(0, 1920), y_range=(0, 1080))
        # Rövid, alig elmozduló koppintás az app területén -> érvényes
        tr.feed(osk_proxy.EV_ABS, osk_proxy.ABS_MT_POSITION_X, 500, now=1.0)
        tr.feed(osk_proxy.EV_ABS, osk_proxy.ABS_MT_POSITION_Y, 300, now=1.0)
        tr.feed(osk_proxy.EV_KEY, osk_proxy.BTN_TOUCH, 1, now=1.0)
        tr.feed(osk_proxy.EV_ABS, osk_proxy.ABS_MT_POSITION_Y, 310, now=1.04)
        self.assertEqual(
            tr.feed(osk_proxy.EV_KEY, osk_proxy.BTN_TOUCH, 0, now=1.10, screen_w=1280, screen_h=720, bar_h=56),
            ("tap", "app"),
        )
        # Görgetés/húzás -> elvetve
        tr.feed(osk_proxy.EV_ABS, osk_proxy.ABS_MT_POSITION_X, 500, now=2.0)
        tr.feed(osk_proxy.EV_ABS, osk_proxy.ABS_MT_POSITION_Y, 300, now=2.0)
        tr.feed(osk_proxy.EV_KEY, osk_proxy.BTN_TOUCH, 1, now=2.0)
        tr.feed(osk_proxy.EV_ABS, osk_proxy.ABS_MT_POSITION_Y, 450, now=2.08)
        self.assertEqual(
            tr.feed(osk_proxy.EV_KEY, osk_proxy.BTN_TOUCH, 0, now=2.12, screen_w=1280, screen_h=720, bar_h=56),
            ("ignore", "ignored_drag"),
        )
        # Hosszú nyomás (>0.45 mp) -> elvetve
        tr.feed(osk_proxy.EV_ABS, osk_proxy.ABS_MT_POSITION_X, 500, now=3.0)
        tr.feed(osk_proxy.EV_ABS, osk_proxy.ABS_MT_POSITION_Y, 300, now=3.0)
        tr.feed(osk_proxy.EV_KEY, osk_proxy.BTN_TOUCH, 1, now=3.0)
        self.assertEqual(
            tr.feed(osk_proxy.EV_KEY, osk_proxy.BTN_TOUCH, 0, now=3.70, screen_w=1280, screen_h=720, bar_h=56),
            ("ignore", "ignored_long_press"),
        )
        # Billentyűzet saját felületére eső érintés -> elvetve
        tr.feed(osk_proxy.EV_ABS, osk_proxy.ABS_MT_POSITION_X, 500, now=4.0)
        tr.feed(osk_proxy.EV_ABS, osk_proxy.ABS_MT_POSITION_Y, 750, now=4.0)  # ~500px >= 720-56-260=404
        tr.feed(osk_proxy.EV_KEY, osk_proxy.BTN_TOUCH, 1, now=4.0)
        self.assertEqual(
            tr.feed(osk_proxy.EV_KEY, osk_proxy.BTN_TOUCH, 0, now=4.08, screen_w=1280, screen_h=720, bar_h=56, kb_h=260, kb_open=True),
            ("ignore", "ignored_osk"),
        )

    def test_split_view_first_tap_and_tile_launch_grace(self):
        g = osk_proxy.OskTapGate(gate_enabled=True, switch_grace_s=0.35)
        g.on_window_changed("chromium:win1", now=1.0)
        # Osztott nézet: ujj lenn van, miközben az ablakfókusz átvált win2-re
        g.on_touch_down()
        g.on_window_changed("chromium:win2", now=2.0)
        self.assertEqual(g.decide_open(now=2.02), (False, "auto_focus_blocked"))
        # Ujj felengedése 80 ms után (grace-en belül!) -> ellenőrzés után ELSŐ koppintásra feljön!
        self.assertEqual(g.on_tap(now=2.08, has_field=True), "pending_suppressed")
        self.assertEqual(g.resolve_pending_reveal(has_field=True, now=2.15), "reveal_suppressed")
        # Másik ablak üres részére koppintva (fókuszvesztés) viszont nem jön fel!
        g.on_touch_down()
        g.on_window_changed("chromium:win2b", now=3.0)
        self.assertEqual(g.decide_open(now=3.02), (False, "auto_focus_blocked"))
        self.assertEqual(g.on_tap(now=3.08, has_field=True), "pending_suppressed")
        self.assertEqual(g.resolve_pending_reveal(has_field=False, now=3.15), "focus_lost")

        # Csempéről indítás: az ujj felengedése megelőzi az ablakváltást -> grace él!
        g.on_touch_down()
        g.on_tap(now=5.0)
        g.on_window_changed("chromium:win3", now=5.12)
        self.assertEqual(g.decide_open(now=5.2), (False, "auto_focus_blocked"))
        self.assertEqual(g.on_tap(now=5.25), "ignored_switch_tap")
        self.assertTrue(g.suppressed_pending)

    def test_manual_close_ignores_link_tap_but_allows_new_signal(self):
        g = osk_proxy.OskTapGate(gate_enabled=True, new_signal_after_close_s=0.45)
        g.on_window_changed("chromium:win1", now=1.0)
        self.assertEqual(g.on_manual_toggle(is_shown=True, is_suppressed=False, now=2.0), "hide")
        g.on_osk_closed(by_focus_loss=False)
        # Koppintás (pl. linkre) kézi bezárás után -> NEM fedi fel a visszatartott billentyűzetet!
        self.assertEqual(g.on_tap(now=3.0), "ignored_manual_closed")
        self.assertTrue(g.manual_closed)
        # Későbbi (0.45 mp utáni) auto-fókusz jelzés sem nyitja ki
        self.assertEqual(g.decide_open(now=3.8), (False, "manual_closed"))
        # Friss koppintás + azonnali új IM jelzés (pl. másik mező) -> engedélyezve
        self.assertEqual(g.on_tap(now=5.0), "ignored_manual_closed")
        self.assertEqual(g.decide_open(now=5.15), (True, "new_signal_after_manual_close"))

    def test_calculator_manual_only_and_input_uevent_parse(self):
        self.assertTrue(osk_proxy.is_calculator_app_id("org.gnome.Calculator"))
        self.assertTrue(osk_proxy.is_calculator_app_id("gnome-calculator"))
        self.assertFalse(osk_proxy.is_calculator_app_id("chromium"))

        g = osk_proxy.OskTapGate(gate_enabled=True)
        g.on_window_changed("org.gnome.Calculator:ext-1", now=1.0)
        self.assertEqual(g.on_tap(now=2.0, is_calculator=True), "ignored_calculator")
        self.assertEqual(g.decide_open(now=2.1, is_calculator=True), (False, "calculator_manual_only"))
        self.assertEqual(g.on_manual_toggle(is_shown=False, is_suppressed=True, now=3.0), "reveal_suppressed")
        self.assertEqual(g.decide_open(now=3.05, is_calculator=True), (True, "manual_btn"))

        # Hotplug netlink uevent felismerés (kernel és libudev bináris fejléccel is)
        self.assertTrue(osk_proxy.is_input_uevent(b"add@/devices/input/event0\x00ACTION=add\x00SUBSYSTEM=input\x00"))
        self.assertTrue(osk_proxy.is_input_uevent(b"libudev\x00\xfe\xed\xca\xfeACTION=change\x00SUBSYSTEM=input\x00"))
        self.assertFalse(osk_proxy.is_input_uevent(b"add@/devices/usb\x00ACTION=add\x00SUBSYSTEM=usb\x00"))

    def test_hide_key_xkb_parse_and_layout_all_views(self):
        km = (
            'xkb_keymap {\n'
            '  xkb_keycodes { <K01> = 202; <K02> = 36; };\n'
            '  xkb_symbols { key <K01> { [ F24 ] }; key <K02> { [ Return ] }; };\n'
            '};\n'
        )
        self.assertEqual(osk_proxy.parse_xkb_keysym_evdev_codes(km), {194})
        # A squeekboard hexadecimális keysym-értéket küld (0xffd5 = F24, 0x10081265 = XF86KbdInputAssistCancel)
        km_hex = (
            'xkb_keymap {\n'
            '  xkb_keycodes "squeekboard" { minimum = 8; maximum = 255; <I29> = 29; };\n'
            '  xkb_symbols "squeekboard" { key <I29> { [ 0xffd5 ] }; };\n'
            '};\n'
        )
        self.assertEqual(osk_proxy.parse_xkb_keysym_evdev_codes(km_hex), {21})
        km_hex2 = (
            'xkb_keymap {\n'
            '  xkb_keycodes { <K1> = 200; <K2> = 36; };\n'
            '  xkb_symbols { key <K1> { [ 0x10081265 ] }; key <K2> { [ 0xff0d ] }; };\n'
            '};\n'
        )
        self.assertEqual(osk_proxy.parse_xkb_keysym_evdev_codes(km_hex2), {192})
        # Más hex kód nem számít elrejtő gombnak
        km_other = (
            'xkb_keymap {\n'
            '  xkb_keycodes { <I29> = 29; };\n'
            '  xkb_symbols { key <I29> { [ 0x79 ] }; };\n'
            '};\n'
        )
        self.assertEqual(osk_proxy.parse_xkb_keysym_evdev_codes(km_other), set())

        # Magyar kiosztás: minden nézet 5 soros, nincs földgömb/menü, nincs numbers/eschars,
        # az alsó sor jobb szélén a hide_kb áll, és minden sor pontosan COLS alapgomb széles.
        yaml_path = os.path.join(_helpers.SRC, "squeekboard-hu.yaml")
        with open(yaml_path, encoding="utf-8") as f:
            txt = f.read()
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML nincs telepítve")
        data = yaml.safe_load(txt)
        outlines = data["outlines"]
        buttons = data["buttons"]
        self.assertIn("hide_kb", buttons)
        self.assertEqual(buttons["hide_kb"]["keysym"], "F24")
        self.assertEqual(buttons["hide_kb"]["icon"], "nav-keyboard-hide-symbolic")
        self.assertNotIn("preferences", buttons)
        self.assertNotIn("show_prefs", txt)
        self.assertEqual(set(data["views"]), {"base", "upper", "symbols", "emoji_1", "emoji_2", "emoji_3"})
        for nm, o in outlines.items():
            self.assertEqual(o["height"], 30, nm)

        def row_width(row_str):
            total = 0.0
            for k in row_str.split():
                b = buttons.get(k)
                oname = b["outline"] if b and "outline" in b else "default"
                total += float(osk_layout.KEY_WIDTHS[oname])
            return total

        for view_name, rows in data["views"].items():
            self.assertEqual(len(rows), osk_layout.ROWS, view_name)
            last_keys = rows[-1].split()
            self.assertEqual(last_keys[-3:], ["Left", "Right", "hide_kb"], f"{view_name}: {last_keys}")
            for i, r in enumerate(rows):
                self.assertAlmostEqual(row_width(r), osk_layout.COLS, places=4, msg=f"{view_name} sor {i}")

    def test_hide_key_dropped_by_proxy_never_forwarded(self):
        import tempfile
        from unittest import mock

        if not hasattr(socket, "AF_UNIX"):
            self.skipTest("AF_UNIX nem támogatott")
        c_peer, c_sock = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        s_sock, s_peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        anim = osk_proxy.AnimClient("dummy-wayland")
        gate = osk_proxy.OskTapGate(gate_enabled=True)
        sess = osk_proxy.SqueekboardProxySession(c_sock, s_sock, anim, tap_gate=gate)
        sess.vkm_ids.add(9)
        try:
            km = (
                b'xkb_keymap {\n'
                b'  xkb_keycodes { <K01> = 202; <K02> = 36; };\n'
                b'  xkb_symbols { key <K01> { [ F24 ] }; key <K02> { [ Return ] }; };\n'
                b'};\x00'
            )
            tf = tempfile.TemporaryFile()
            try:
                tf.write(km)
                tf.flush()
                create_pkt = osk_proxy.wl_msg(9, osk_proxy.VKM_CREATE_VIRTUAL_KEYBOARD, struct.pack("<II", 7, 15))
                km_pkt = osk_proxy.wl_msg(15, osk_proxy.VK_KEYMAP, struct.pack("<II", 1, len(km)))
                hide_dn = osk_proxy.wl_msg(15, osk_proxy.VK_KEY, struct.pack("<III", 10, 194, 1))
                hide_up = osk_proxy.wl_msg(15, osk_proxy.VK_KEY, struct.pack("<III", 20, 194, 0))
                ret_dn = osk_proxy.wl_msg(15, osk_proxy.VK_KEY, struct.pack("<III", 30, 28, 1))
                osk_proxy._send_wl(c_peer, create_pkt + km_pkt + hide_dn + hide_up + ret_dn, [tf.fileno()])
                with mock.patch.object(osk_proxy, "_dbus_set_osk_async") as m_hide:
                    self.assertTrue(sess.handle_client())
                    m_hide.assert_called_once_with(False)
                self.assertTrue(gate.manual_closed)
                self.assertTrue(sess._manual_hide_pending)
                fwd, sfds = osk_proxy._recv_wl(s_peer)
                for _fd in sfds:
                    os.close(_fd)
                pkts, _ = osk_proxy.iter_wl_messages(fwd)
                key_ev_codes = [struct.unpack_from("<III", p, 8)[1] for oid, op, p in pkts if oid == 15 and op == osk_proxy.VK_KEY]
                self.assertEqual(key_ev_codes, [28], "csak Return juthat tovább, F24 (194) SOHA")
            finally:
                tf.close()
        finally:
            sess.close()
            c_peer.close()
            s_peer.close()

    def test_supervision_loop_not_killed_by_cleanup_and_restored_by_post_update(self):
        cfg_p = os.path.join(_helpers.REPO, "config.sh")
        if not os.path.isfile(cfg_p):
            cfg_p = os.path.join(os.path.dirname(_helpers.SRC), "config.sh")
        with open(cfg_p, encoding="utf-8") as f:
            cfg = f.read()
        self.assertNotIn('pkill -u "$ME" -f "$APP/osk_proxy.py"', cfg)
        self.assertIn('pkill -u "$ME" -f "^[^ ]*python3? $APP/osk_proxy[.]py"', cfg)
        # Ellenőrizzük a regexet: illik a valódi python folyamatra, NEM illik az sh -c hurokra
        pat = re.compile(r"^[^ ]*python3? /opt/pi5-touch-home/osk_proxy[.]py")
        self.assertIsNotNone(pat.search("python3 /opt/pi5-touch-home/osk_proxy.py"))
        self.assertIsNone(pat.search("sh -c sleep 3; while kill -0 967; do python3 /opt/pi5-touch-home/osk_proxy.py; done"))
        with open(os.path.join(_helpers.SRC, "post_update.py"), encoding="utf-8") as f:
            pu = f.read()
        self.assertIn("osk_loop_pat", pu)
        self.assertIn("start_new_session=True", pu)

    def test_a2_repeated_same_row_tap_queries_current_abs_and_unknown_ignored(self):
        # 1. Ha a kernel nem küldi újra az azonos Y-t, a callback adja meg a valódi sáv-pozíciót
        tr = osk_proxy.TouchGestureTracker(
            x_range=(0, 1920),
            y_range=(0, 1080),
            get_current_x=lambda: 960,
            get_current_y=lambda: 1050,  # alsó sáv (~700 px >= 664 px)
        )
        tr.feed(osk_proxy.EV_KEY, osk_proxy.BTN_TOUCH, 1, now=1.0, screen_w=1280, screen_h=720, bar_h=56)
        self.assertEqual(
            tr.feed(osk_proxy.EV_KEY, osk_proxy.BTN_TOUCH, 0, now=1.08, screen_w=1280, screen_h=720, bar_h=56),
            ("ignore", "ignored_bar"),
        )
        # 2. Ha még lekérdezéssel sem ismert a koordináta, NEM számít app-koppintásnak!
        tr_unk = osk_proxy.TouchGestureTracker(
            x_range=(0, 1920),
            y_range=(0, 1080),
            get_current_x=lambda: None,
            get_current_y=lambda: None,
        )
        tr_unk.feed(osk_proxy.EV_KEY, osk_proxy.BTN_TOUCH, 1, now=2.0, screen_w=1280, screen_h=720, bar_h=56)
        self.assertEqual(
            tr_unk.feed(osk_proxy.EV_KEY, osk_proxy.BTN_TOUCH, 0, now=2.08, screen_w=1280, screen_h=720, bar_h=56),
            ("ignore", "ignored_unknown_pos"),
        )
        self.assertEqual(osk_proxy.classify_touch_region(None, 720, 56), "unknown")

    def test_a1_and_a5_state_and_reload_markers(self):
        import tempfile
        from unittest import mock
        import post_update
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": td}):
                self.assertIsNone(osk_proxy.read_osk_shown_state())
                self.assertTrue(osk_proxy.write_osk_state(False, kb_h=0))
                self.assertIs(osk_proxy.read_osk_shown_state(), False)
                self.assertTrue(osk_proxy.write_osk_state(True, kb_h=360))
                self.assertIs(osk_proxy.read_osk_shown_state(), True)

                self.assertEqual(post_update.waybar_reload_remaining_s(), 0.0)
                post_update._set_waybar_reload_deadline(5.0)
                self.assertGreater(post_update.waybar_reload_remaining_s(), 1.0)
                # Lejárt marker törlődik és 0.0-t ad vissza
                post_update._set_waybar_reload_deadline(-1.0)
                self.assertEqual(post_update.waybar_reload_remaining_s(), 0.0)
                self.assertFalse(os.path.exists(post_update.waybar_reload_marker_path()))



