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

    # ---- M-03: wl_mon újracsatlakozás és kapuvédelem ----
    def test_m03_wl_mon_reconnect_and_gate_guard_and_accept_error_handling(self):
        src = (ROOT / "src" / "osk_proxy.py").read_text(encoding="utf-8")
        self.assertIn("def _maybe_reconnect_wl_mon", src)
        self.assertIn("tap_gate.gate_enabled = bool(input_devs) and (wl_mon is not None)", src)
        # Két helyen: input uevent és eszközeltávolítás
        self.assertGreaterEqual(
            src.count("tap_gate.gate_enabled = bool(input_devs) and (wl_mon is not None)"), 2
        )
        # accept() / connect() OSError kivételkezelve
        i_acc = src.find("cs, _ = srv.accept()")
        self.assertGreater(i_acc, 0)
        self.assertIn("except OSError:", src[i_acc:i_acc + 600])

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
        self.assertTrue(apps_swipe.AppsSwipeController(_App(ask=_Modal(True)))._is_blocked())
        self.assertTrue(apps_swipe.AppsSwipeController(_App(sf=_Frame(cat_modal=_Modal(True))))._is_blocked())
        self.assertTrue(apps_swipe.AppsSwipeController(_App(ctx_vis=True))._is_blocked())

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

    # ---- Maradék 2: Android Beállítások retry Play Áruház zárás után ----
    def test_android_launch_retries_when_surface_missing_after_close(self):
        cmds = []

        def fake_run(cmd, timeout=10):
            cmds.append(list(cmd))
            return 0, "", ""

        with mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0"}, clear=False), \
             mock.patch("os.path.isfile", return_value=True), \
             mock.patch.object(android, "activate_existing_window", return_value=False), \
             mock.patch.object(android, "_fast_container_state", return_value="running"), \
             mock.patch.object(android, "start_session_and_wait", return_value=(True, "ok")), \
             mock.patch.object(android, "_focus_window", side_effect=[False, True]), \
             mock.patch.object(android, "waydroid_window_ids", return_value=[]), \
             mock.patch.object(android, "ensure_fixed_window_size", return_value=True), \
             mock.patch.object(android, "_run", side_effect=fake_run), \
             mock.patch("time.sleep"):
            os.environ.pop("PTH_TEST", None)
            ok, _msg = android.launch_app("com.android.settings")
        self.assertTrue(ok)
        launch_cmds = [c for c in cmds if "launch-keep" in c]
        self.assertEqual(len(launch_cmds), 2)


if __name__ == "__main__":
    unittest.main()
