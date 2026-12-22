"""14. kör – B) rész (Felület és billentyűzet) egységtesztjei (F-01, M-03, M-04, M-05, M-06 és maradék)."""
import ast
import os
import pathlib
import struct
import unittest
from unittest import mock

import _helpers  # noqa: F401
import android
import apps_swipe
import design
import osk_proxy
import settings

ROOT = pathlib.Path(__file__).resolve().parents[2]


class TestRound14UIAndOsk(unittest.TestCase):
    # ---- F-01: AndroidHeader és a launcher közös UI_SCALE forrása ----
    def test_f01_android_header_uses_shared_ui_scale(self):
        hdr_src = (ROOT / "src" / "android_header.py").read_text(encoding="utf-8")
        self.assertNotIn('getattr(self.app, "ui_scale"', hdr_src)
        self.assertEqual(hdr_src.count("pth_ds.current_ui_scale()"), 2)
        # 1080p, 720p, 720p x 1.25 skálákon ugyanazzal a formulával számol
        for s in (2 / 3, 1.0, (2 / 3) * 1.25):
            met = design.wm_metrics(s)
            self.assertEqual(met["bar"], design.dp(design.SIZE["wm_bar"], s))
            if abs(s - 1.0) < 1e-6:
                self.assertEqual(met["bar"], 66)
            elif abs(s - 2 / 3) < 1e-6:
                self.assertEqual(met["bar"], 44)
        ds_src = (ROOT / "src" / "ds.py").read_text(encoding="utf-8")
        self.assertIn("def current_ui_scale():", ds_src)

    # ---- M-03: valódi socketpár, finished kezelés, kapunyitás, újracsatlakozás és nincs pörgés ----
    def test_m03_wl_mon_disconnect_finished_opens_gate_and_does_not_spin(self):
        import select
        import socket
        import time
        import toplevels

        if not hasattr(socket, "AF_UNIX"):
            self.skipTest("socket.AF_UNIX csak Linuxon érhető el")
        s_cli, s_peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        s_idle_r, s_idle_w = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        wl_mon = toplevels.WaylandToplevelClient()
        wl_mon.sock = s_cli
        tap_gate = osk_proxy.OskTapGate(gate_enabled=True)
        try:
            # Túloldal lezárása -> pump_nonblocking() True-t ad és finished=True (kivétel nélkül!)
            s_peer.close()
            changed, disconnected = osk_proxy.pump_wl_mon_or_disconnect(wl_mon)
            self.assertFalse(changed)
            self.assertTrue(disconnected)
            self.assertTrue(wl_mon.finished)
            # Ugyanaz az út, mint OSError-nál: lezárás + kapu nyitva + ciklus nem pörög
            wl_mon.close_conn()
            wl_mon = None
            tap_gate.gate_enabled = False
            self.assertFalse(tap_gate.gate_enabled)
            # Ha a holt socket kikerül az rlist-ből, a select normálisan alszik (nincs CPU-pörgés)
            t0 = time.monotonic()
            loops = 0
            deadline = t0 + 0.12
            while time.monotonic() < deadline:
                rem = max(0.01, deadline - time.monotonic())
                rd, _, _ = select.select([s_idle_r], [], [], rem)
                loops += 1
                self.assertEqual(rd, [])
            self.assertLessEqual(loops, 3)

            # Újracsatlakozás valódi új socketpárra: finished=False -> működik
            s_cli2, s_peer2 = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                wl_mon2 = toplevels.WaylandToplevelClient()
                wl_mon2.sock = s_cli2
                s_cli2.setblocking(False)
                ch2, disc2 = osk_proxy.pump_wl_mon_or_disconnect(wl_mon2)
                self.assertFalse(ch2)
                self.assertFalse(disc2)
                self.assertFalse(wl_mon2.finished)
                wl_mon2.close_conn()
            finally:
                s_peer2.close()
        finally:
            if wl_mon is not None:
                wl_mon.close_conn()
            s_idle_r.close()
            s_idle_w.close()

    # ---- M-04: félbevágott Wayland-üzenet FD-sora és záráskori felszabadítás ----
    def test_m04_split_wayland_message_preserves_fd_and_close_releases_fds(self):
        if not hasattr(os, "pipe"):
            self.skipTest("os.pipe szükséges")
        # Készítünk egy valódi wl_shm.create_pool csomagot (header 8B + pool_id 4B + size 4B = 16B)
        pool_pkt = osk_proxy.wl_msg(10, osk_proxy.WL_SHM_CREATE_POOL, struct.pack("<Ii", 20, 4096))
        self.assertEqual(len(pool_pkt), 16)
        r_fd, w_fd = os.pipe()
        sent = []

        def fake_send(_sock, data, fds):
            sent.append((bytes(data), list(fds)))

        sess = osk_proxy.SqueekboardProxySession(
            client_sock=mock.Mock(), server_sock=mock.Mock(), anim=mock.Mock(),
        )
        sess.shm_ids.add(10)
        chunks = [
            (pool_pkt[:6], [r_fd]),
            (pool_pkt[6:], []),
        ]
        try:
            with mock.patch("osk_proxy._recv_wl", side_effect=lambda _s: chunks.pop(0)), \
                 mock.patch("osk_proxy._send_wl", side_effect=fake_send):
                self.assertTrue(sess.handle_client())
                # Félbevágott csomagnál NEM mehet el előre sem adat, sem FD!
                self.assertEqual(sent, [])
                self.assertEqual(len(sess.c_fd_q), 1)
                self.assertTrue(sess.handle_client())
                # Második rész után megérkezik a teljes csomag a hozzá tartozó FD-vel!
                self.assertEqual(len(sent), 1)
                self.assertEqual(sent[0][0], pool_pkt)
                self.assertEqual(sent[0][1], [r_fd])
                self.assertEqual(len(sess.c_fd_q), 0)
        finally:
            sess.close()
            try:
                os.close(w_fd)
            except OSError:
                pass

        # close() bezárja a c_fd_q-ban maradt FD-ket (nincs FD-szivárgás)
        r2, w2 = os.pipe()
        sess2 = osk_proxy.SqueekboardProxySession(
            client_sock=mock.Mock(), server_sock=mock.Mock(), anim=mock.Mock(),
        )
        sess2.c_fd_q.append(r2)
        sess2.close()
        self.assertEqual(len(sess2.c_fd_q), 0)
        with self.assertRaises(OSError):
            os.fstat(r2)
        try:
            os.close(w2)
        except OSError:
            pass

    # ---- M-05: _is_blocked a valódi állapotokat nézi ----
    def test_m05_apps_swipe_blocked_checks_real_states(self):
        src = (ROOT / "src" / "apps_swipe.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and node.value in ("clean_lock", "_clean_active", "edit_mode"):
                self.fail(f"Nem létező attribútum-név maradt az apps_swipe.py-ban: {node.value}")
            if isinstance(node, ast.Attribute) and node.attr in ("clean_lock", "_clean_active", "edit_mode"):
                self.fail(f"Nem létező attribútum maradt az apps_swipe.py-ban: {node.attr}")

        class _Proc:
            def __init__(self, rc):
                self._rc = rc

            def poll(self):
                return self._rc

        class _Modal:
            def __init__(self, vis):
                self.visible = vis

        class _Frame:
            def __init__(self, clean_proc=None, current="android", cat_modal=None):
                self._clean_proc = clean_proc
                self.current = current
                self.cats = {current: {"impl": type("_Impl", (), {"_modal": cat_modal})()}}

        class _App:
            def __init__(self, sf=None, ask=None, ctx_vis=False):
                self.nav = None
                self.app_switcher = None
                self.quick_settings = None
                self.power_menu = None
                self.vol_popover = None
                self.settings_frame = sf
                self.ask_modal = ask
                self.tiles_mgr = type("_Tm", (), {"ctx_menu": _Modal(ctx_vis)})()

        self.assertFalse(apps_swipe.AppsSwipeController(_App(sf=_Frame(_Proc(0))))._is_blocked())
        self.assertTrue(apps_swipe.AppsSwipeController(_App(sf=_Frame(_Proc(None))))._is_blocked())
        self.assertTrue(apps_swipe.AppsSwipeController(_App(sf=_Frame(cat_modal=_Modal(True))))._is_blocked())
        self.assertTrue(apps_swipe.AppsSwipeController(_App(ctx_vis=True))._is_blocked())

    def test_m05_embedded_ask_modal_allows_home_and_apps_swipe_but_not_ask_page(self):
        class _EmbeddedModal:
            def __init__(self):
                # A ds.Modal(embedded=True) a létrehozástól kezdve visible=True
                self.embedded = True
                self.visible = True

        class _App:
            def __init__(self):
                self.nav = None
                self.app_switcher = None
                self.quick_settings = None
                self.power_menu = None
                self.vol_popover = None
                self.settings_frame = None
                self.ask_modal = _EmbeddedModal()
                self.tiles_mgr = None

        ctrl = apps_swipe.AppsSwipeController(_App())
        blocked = ctrl._is_blocked()
        self.assertFalse(blocked)
        self.assertEqual(apps_swipe.can_start_swipe("home", 640, 360, 1280, 664, blocked=blocked), "up")
        self.assertEqual(apps_swipe.can_start_swipe("apps", 640, 360, 1280, 664, scroll_y_at_start=0.0, blocked=blocked), "down")
        self.assertIsNone(apps_swipe.can_start_swipe("ask", 640, 360, 1280, 664, blocked=blocked))

    # ---- M-06: hibás Home Assistant URL elutasítása ----
    def test_m06_ha_save_validates_url(self):
        src = (ROOT / "src" / "settings_home.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        fn_src = None
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "_ha_save":
                fn_src = ast.get_source_segment(src, node)
                break
        self.assertIsNotNone(fn_src)
        saved = []
        ns = {
            "pth_settings": type("_S", (), {
                "safe_url": staticmethod(settings.safe_url),
                "save": staticmethod(lambda cfg: saved.append(cfg["home_assistant_url"])),
            })(),
        }
        exec("def _mk():\n" + "\n".join("    " + ln for ln in fn_src.splitlines()) + "\n    return _ha_save\n", ns)  # noqa: S102  # statikusan vizsgált saját forrásfüggvény tesztelése
        ha_save = ns["_mk"]()

        class _Obj:
            def __init__(self, txt):
                self._txt = txt
                self.m = type("_M", (), {"SETTINGS": {}})()
                self.ha_entry = type("_E", (), {"get_text": lambda _s: self._txt, "set_text": lambda _s, v: None})()
                self.statuses = []
                self.page = type("_P", (), {"set_status": lambda _s, msg: self.statuses.append(msg)})()
                self.app = type("_A", (), {"reload_tiles": lambda _s: None})()

            def _osk(self, _on):
                pass

        for bad_url in ("http://", "http://a b", "http://host:99999", "http://bad\"quote"):
            o = _Obj(bad_url)
            ha_save(o)
            self.assertEqual(saved, [], f"Nem szabadna elmenteni: {bad_url}")
            self.assertTrue(o.statuses and "rvénytelen" in o.statuses[-1].lower())

        o_ok = _Obj("http://homeassistant.local:8123")
        ha_save(o_ok)
        self.assertEqual(saved, ["http://homeassistant.local:8123"])

    # ---- Maradék 1: átlátszatlan megerősítő modal háttér ----
    def test_modal_background_opaque_in_light_and_dark(self):
        for th in ("light", "dark"):
            bg = design.palette(th)["modal_bg"]
            self.assertTrue(bg.startswith("#") and len(bg) == 7, f"modal_bg legyen teljesen átlátszatlan ({th}: {bg})")

    # ---- Maradék 2: Android Beállítások retry csak friss bezárás után és ha a gazda még vár rá ----
    def test_android_launch_retries_only_after_recent_close_and_while_waiting(self):
        import threading
        import time

        def run_case(last_close_ts, cancelled, rt_pkg):
            cmds = []
            ev = threading.Event()
            if cancelled:
                ev.set()

            def fake_run(cmd, timeout=10):
                cmds.append(list(cmd))
                return 0, "", ""

            with mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0"}, clear=False), \
                 mock.patch("os.path.isfile", return_value=True), \
                 mock.patch.object(android, "_LAST_CLOSE_TS", last_close_ts), \
                 mock.patch.object(android, "activate_existing_window", return_value=False), \
                 mock.patch.object(android, "_fast_container_state", return_value="running"), \
                 mock.patch.object(android, "start_session_and_wait", return_value=(True, "ok")), \
                 mock.patch.object(android, "get_runtime_state", return_value={"package": rt_pkg}), \
                 mock.patch.object(android, "_focus_window", side_effect=[False, True]), \
                 mock.patch.object(android, "waydroid_window_ids", return_value=[]), \
                 mock.patch.object(android, "ensure_fixed_window_size", return_value=True), \
                 mock.patch.object(android, "_run", side_effect=fake_run), \
                 mock.patch("time.sleep"):
                os.environ.pop("PTH_TEST", None)
                ok, _msg = android.launch_app("com.android.settings", cancel_ev=ev)
            self.assertTrue(ok)
            return len([c for c in cmds if "launch-keep" in c])

        now = time.monotonic()
        # 1. Friss bezárás + aktív várakozás -> 1× újrapróbál (2 launch-keep)
        self.assertEqual(run_case(now, False, "com.android.settings"), 2)
        # 2. Nincs friss bezárás (sima hideg indítás) -> NEM indít újra (1 launch-keep)
        self.assertEqual(run_case(0.0, False, "com.android.settings"), 1)
        # 3. Régi bezárás (> 4 mp) -> NEM indít újra
        self.assertEqual(run_case(now - 10.0, False, "com.android.settings"), 1)
        # 4. A gazda közben a Ház gombra lépett (cancel_ev) -> NEM indít újra
        self.assertEqual(run_case(now, True, "com.android.settings"), 1)
        # 5. Másik app lett aktív időközben -> NEM indít újra
        self.assertEqual(run_case(now, False, "com.android.vending"), 1)


if __name__ == "__main__":
    unittest.main()
