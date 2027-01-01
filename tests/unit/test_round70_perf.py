#!/usr/bin/env python3
"""70. kör – egységtesztek a mért erőforrás-pazarlások javításaihoz."""
import json
import os
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

TESTS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(os.path.dirname(TESTS_DIR), "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)
if os.path.join(TESTS_DIR, "unit") not in sys.path:
    sys.path.insert(0, os.path.join(TESTS_DIR, "unit"))

import _helpers  # noqa: E402, F401
from test_round6_resources import pth_keyclick as keyclick  # noqa: E402


class TestKeyclickVisibilityAndIdle(unittest.TestCase):
    """1. pont: gombhang csak tényleges láthatóságra, szünetben elpihen, láthatatlannál azonnal zár."""

    def test_read_osk_shown_follows_live_proxy_state(self):
        """A tényleges láthatóság (osk-state.json) előnyt élvez a squeekboard kérésével szemben."""
        self.assertTrue(hasattr(keyclick, "read_osk_shown"), "hiányzik a read_osk_shown függvény")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "osk-state.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"shown": False, "kb_h": 0, "pid": os.getpid(), "open": False}, f)
            self.assertIs(keyclick.read_osk_shown(p), False)
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"shown": True, "kb_h": 240, "pid": os.getpid(), "open": True}, f)
            self.assertIs(keyclick.read_osk_shown(p), True)
            # Halott PID esetén None (nem megbízható régi állapot)
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"shown": True, "kb_h": 240, "pid": 99999999, "open": True}, f)
            with mock.patch("os.kill", side_effect=ProcessLookupError):
                self.assertIsNone(keyclick.read_osk_shown(p))

    def test_warm_closes_after_idle_hdmi_and_longer_on_bt(self):
        """Látható billentyűzetnél warm() megnyitja, de gépelési szünetben elpihen; BT-n tovább marad nyitva."""
        self.assertTrue(hasattr(keyclick.ClickMixer, "warm"), "hiányzik a ClickMixer.warm()")
        self.assertGreater(keyclick.KEEP_OPEN_BT_S, keyclick.KEEP_OPEN_HDMI_S)

        with mock.patch.object(keyclick, "get_default_sink", return_value="alsa_output.hdmi"):
            m_hdmi = keyclick.ClickMixer(keep_open_idle=None, forced_sink="alsa_output.hdmi")
            try:
                m_hdmi.warm()
                now = time.monotonic()
                self.assertFalse(m_hdmi._want_open)
                self.assertTrue(m_hdmi._need_locked(now))
                self.assertFalse(m_hdmi._need_locked(now + keyclick.KEEP_OPEN_HDMI_S + 0.2))
            finally:
                m_hdmi.close()

        with mock.patch.object(keyclick, "get_default_sink", return_value="bluez_output.AA_BB.1"):
            m_bt = keyclick.ClickMixer(keep_open_idle=None, forced_sink="bluez_output.AA_BB.1")
            try:
                m_bt.warm()
                now = time.monotonic()
                self.assertFalse(m_bt._want_open)
                self.assertTrue(m_bt._need_locked(now + keyclick.KEEP_OPEN_HDMI_S + 0.5))
                self.assertFalse(m_bt._need_locked(now + keyclick.KEEP_OPEN_BT_S + 0.2))
            finally:
                m_bt.close()

    def test_hidden_osk_closes_immediately_without_linger(self):
        """Láthatatlan billentyűzetnél (linger=0) azonnal bezár, nem marad nyitva."""
        m = types.SimpleNamespace(
            _cond=mock.MagicMock(), _want_open=False, _last_needed=time.monotonic(),
            _keep_open_idle=None, _forced_sink="bluez_output.AA_BB.1", _target_sink="bluez_output.AA_BB.1",
            _active=[],
        )
        keyclick.ClickMixer.set_open(m, False, linger=0.0)
        self.assertFalse(keyclick.ClickMixer._need_locked(m, time.monotonic()))

    def test_controller_stops_watchers_when_disabled_and_warms_on_visible(self):
        """Kikapcsolt gombhangnál nem fut figyelő és nincs nyitott csatorna; látható OSK csak bemelegít."""
        state = {"enabled": False, "vol": 15}
        sc = types.SimpleNamespace(reload=lambda: (state["enabled"], state["vol"]))
        mixer = mock.MagicMock()
        server = types.SimpleNamespace(connected=lambda: False, stop=mock.Mock())
        watchers, monitors = [], []

        def mk_watcher(_cb):
            w = mock.MagicMock()
            watchers.append(w)
            return w

        def mk_monitor(_kp, _vis):
            m = mock.MagicMock()
            monitors.append(m)
            return m

        ctrl = keyclick.KeyclickController(sc, mixer, server, mk_watcher, mk_monitor, get_sink=lambda: "hdmi")
        ctrl.sync_settings()
        self.assertEqual(len(watchers), 0)
        self.assertEqual(len(monitors), 0)
        mixer.set_open.assert_called_with(False, linger=0.0)

        # Bekapcsolás
        state["enabled"] = True
        ctrl.sync_settings()
        self.assertEqual(len(watchers), 1)
        self.assertEqual(len(monitors), 1)
        monitors[0].start.assert_called_once()

        # Látható billentyűzet -> warm(), nem set_open(True)
        mixer.reset_mock()
        ctrl.on_osk_visible(True)
        mixer.warm.assert_called_once()
        mixer.set_open.assert_not_called()

        # Láthatatlan billentyűzet -> azonnal zár
        mixer.reset_mock()
        ctrl.on_osk_visible(False)
        mixer.set_open.assert_called_once_with(False, linger=0.0)

        # Újra kikapcsolás -> figyelők leállnak
        state["enabled"] = False
        ctrl.sync_settings()
        monitors[0].stop.assert_called_once()
        watchers[0].stop.assert_called_once()
        ctrl.stop()


class TestSpeakerEventDrivenServer(unittest.TestCase):
    """2. pont: a hangszóró HTTP-kiszolgálója eseményre vár (timeout=None), nem 0,5 mp-es poll-lal."""

    def test_speaker_http_server_waits_without_polling_and_stops_fast(self):
        import http.client
        import selectors
        import socket
        import threading
        import speaker

        select_timeouts = []
        orig_select = selectors.DefaultSelector.select

        def spy_select(self_sel, timeout=None):
            select_timeouts.append(timeout)
            return orig_select(self_sel, timeout=timeout)

        class DummyPlayer:
            state = "SPEAKER_READY"

        cfg = dict(speaker.DEFAULTS, port=0, token="")
        with mock.patch.object(selectors.DefaultSelector, "select", spy_select):
            srv = speaker.SpeakerHTTPServer(("127.0.0.1", 0), speaker.make_handler(cfg, DummyPlayer()))
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                # 1. Valódi kérés kiszolgálása
                con = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                con.request("GET", "/status")
                resp = con.getresponse()
                self.assertEqual(resp.status, 200)
                resp.read()
                con.close()

                time.sleep(0.15)
                # 2. A select() timeout=None-nal (eseményre) várjon, ne 0.5 mp-es pollinggal
                self.assertTrue(select_timeouts, "nem hívódott meg selector.select()")
                self.assertTrue(
                    all(to is None for to in select_timeouts),
                    f"eseményre várás helyett poll timeout volt: {select_timeouts}",
                )

                # 3. Gyors leállás külön ébresztő jelzéssel (< 0.25 mp)
                t0 = time.monotonic()
                srv.shutdown()
                t.join(timeout=1.0)
                dt = time.monotonic() - t0
                self.assertFalse(t.is_alive())
                self.assertLess(dt, 0.25)
            finally:
                srv.server_close()

        # 4. A port azonnal felszabadult
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        finally:
            s.close()


class TestCpuGraphSamplingAndVisibility(unittest.TestCase):
    """3. pont: CPU-grafikon olcsó mintavétel (1 előre nyitott fd, gyűrűpuffer), hézagmentes jitter-tűrés."""

    def test_cpu_load_uses_single_pread_and_handles_jitter_without_gaps(self):
        import topbar

        # 1. Legyen előre megnyitott olvasó (ProcStatReader vagy close() támogatás)
        self.assertTrue(hasattr(topbar, "ProcStatReader"), "hiányzik az egyetlen nyitott fd-s ProcStatReader")

        with tempfile.TemporaryDirectory() as d:
            stat_p = os.path.join(d, "stat")
            samples_raw = [
                b"cpu  100 0 100 800 0 0 0 0 0 0\n",
                b"cpu  150 0 150 800 0 0 0 0 0 0\n",  # +100 busy, +0 idle -> 100%
                b"cpu  150 0 150 900 0 0 0 0 0 0\n",  # +0 busy, +100 idle -> 0%
                b"cpu  175 0 175 950 0 0 0 0 0 0\n",  # +50 busy, +50 idle -> 50%
            ]
            with open(stat_p, "wb") as f:
                f.write(samples_raw[0])
            reader = topbar.ProcStatReader(stat_p)
            try:
                now_box = [100.0]
                cl = topbar.CpuLoad(read=reader, clock=lambda: now_box[0])
                # 1,55 mp-es GLib-csúszás nem okozhat hézagot (None)!
                with open(stat_p, "wb") as f:
                    f.write(samples_raw[1])
                now_box[0] = 101.55
                cl.sample()
                self.assertAlmostEqual(cl.now, 100.0, places=1)
                self.assertEqual(cl.bars[-1], cl.now)
                # Túl korai (0.2 mp) hívás nem dupláz mintát
                now_box[0] = 101.75
                cl.sample()
                self.assertAlmostEqual(cl.now, 100.0, places=1)
                # Következő normál 1 mp
                with open(stat_p, "wb") as f:
                    f.write(samples_raw[2])
                now_box[0] = 102.60
                cl.sample()
                self.assertAlmostEqual(cl.now, 0.0, places=1)
                # Előző minta nem None (nincs hézag)
                self.assertIsNotNone(cl.bars[-2])
                # Valódi nagy kimaradás (5 mp) -> None hézagok, nincs hamis kiugrás
                with open(stat_p, "wb") as f:
                    f.write(samples_raw[3])
                now_box[0] = 107.60
                cl.sample()
                self.assertIsNone(cl.now)
            finally:
                reader.close()

    def test_cpu_step_skips_drawing_when_hidden_and_coalesces_timer(self):
        """Takarásban csak mér (0 rajz/changed/say_now), külső órával összevonva nem indít külön időzítőt."""
        import ast

        added, removed = [], []
        fake_glib = types.SimpleNamespace(
            timeout_add_seconds=lambda sec, fn: (added.append((sec, fn)), len(added))[1],
            source_remove=lambda sid: removed.append(sid),
        )
        with open(os.path.join(SRC_DIR, "topbar.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read(), filename="topbar.py")
        cls_node = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "TopBar")
        want = {"_sync_cpu_timer", "set_cpu_driver", "cpu_step", "wake"}
        ns = {"GLib": fake_glib}
        for node in cls_node.body:
            if isinstance(node, ast.FunctionDef) and node.name in want:
                mod = ast.Module(body=[node], type_ignores=[])
                ast.fix_missing_locations(mod)
                exec(compile(mod, "topbar.py", "exec"), ns)  # noqa: S102
        fns = {k: ns[k] for k in want}
        load = mock.Mock()
        load.sample.return_value = True
        load.clock.return_value = 10.0
        load.at = 10.0
        graph = mock.Mock()
        cpu = types.SimpleNamespace(load=load, graph=graph, say_now=mock.Mock())
        visible = mock.Mock(return_value=True)
        changed = mock.Mock()
        bar = types.SimpleNamespace(
            _cpu_on=True, _cpu_driven=False, _cpu_hidden=False, _cpu_src=0,
            cpu=cpu, visible=visible, changed=changed, _cpu_beat=lambda: True,
        )
        for name, fn in fns.items():
            setattr(bar, name, types.MethodType(fn, bar))

        # Külső óra hajtja, rejtve (pl. képkeret) -> nincs saját időzítő, és cpu_step nem rajzol
        bar.set_cpu_driver(True, hidden=True)
        self.assertEqual(len(added), 0)
        bar.cpu_step()
        load.sample.assert_called_once()
        visible.assert_not_called()
        changed.assert_not_called()
        graph.queue_draw.assert_not_called()
        cpu.say_now.assert_not_called()

        # App mögött: külső óra megáll -> saját 1 mp-es időzítő indul, rajzolás továbbra sincs
        bar.set_cpu_driver(False, hidden=True)
        self.assertEqual(len(added), 1)
        self.assertEqual(bar._cpu_src, 1)

        # Visszatérés Kezdőlapra: külső óra átveszi -> saját időzítő törlődik, wake() rajzol
        bar.set_cpu_driver(True, hidden=False)
        self.assertEqual(removed, [1])
        self.assertEqual(bar._cpu_src, 0)
        bar.wake()
        cpu.say_now.assert_called_once()
        graph.queue_draw.assert_called_once()


class TestVncGuardSingleLoop(unittest.TestCase):
    """4. pont: egyszerre csak egy VNC-őr hurok és egy őr, frissítés után is; leálláskor újraindul."""

    def test_already_running_exits_with_75(self):
        import vnc_guard

        self.assertEqual(getattr(vnc_guard, "EXIT_ALREADY_RUNNING", None), 75)
        with mock.patch.object(vnc_guard, "fcntl", mock.MagicMock()), \
             mock.patch.object(vnc_guard, "_acquire_single_instance_lock", return_value=None):
            self.assertEqual(vnc_guard.run_loop(), 75)

    def test_supervisor_loop_cmd_stops_on_75_and_restarts_on_crash(self):
        import vnc_guard

        self.assertTrue(hasattr(vnc_guard, "supervisor_loop_cmd"), "hiányzik a supervisor_loop_cmd")
        cmd = vnc_guard.supervisor_loop_cmd("/opt/pi5-touch-home/vnc_guard.py")
        self.assertIn("75", cmd)
        self.assertIn("break", cmd)
        self.assertIn("while kill -0", cmd)

    def test_post_update_cleans_old_vnc_loop_and_config_breaks_on_75(self):
        import pathlib
        import post_update

        cfg_sh = (pathlib.Path(SRC_DIR).parent / "config.sh").read_text(encoding="utf-8")
        vnc_line = next(ln for ln in cfg_sh.splitlines() if "while kill -0" in ln and "vnc_guard.py" in ln)
        self.assertIn("75", vnc_line)
        self.assertIn("break", vnc_line)

        cmds = []

        def fake_run(cmd, timeout=15, env=None):
            cmds.append(list(cmd))
            return 0

        with mock.patch.object(post_update, "_run", side_effect=fake_run), \
             mock.patch.object(post_update, "_labwc_pid", return_value=1234), \
             mock.patch.object(post_update, "restart_speaker", return_value="ok"), \
             mock.patch.object(post_update, "_log"), \
             mock.patch.object(post_update, "_set_waybar_reload_deadline"), \
             mock.patch.object(post_update.os.path, "isfile", return_value=True):
            post_update.reload_session()

        loop_kill = [i for i, c in enumerate(cmds) if c[0] == "pkill" and any("while kill -0" in x and "vnc_guard" in x for x in c)]
        hup_kill = [i for i, c in enumerate(cmds) if c[0] == "pkill" and "-HUP" in c and any("vnc_guard" in x for x in c)]
        ens = [i for i, c in enumerate(cmds) if any("vnc_guard.py" in x for x in c) and "--ensure" in c]
        self.assertTrue(loop_kill, f"post_update nem állítja le a régi VNC-őr hurkot: {cmds}")
        self.assertTrue(hup_kill and ens)
        self.assertLess(loop_kill[0], ens[0])
        self.assertLess(hup_kill[0], ens[0])

    def test_ensure_spawns_supervisor_loop_when_labwc_pid_present(self):
        import vnc_guard

        spawned = []
        with mock.patch.dict(os.environ, {"LABWC_PID": str(os.getpid())}, clear=False), \
             mock.patch.dict(os.environ, {"PTH_TEST": ""}, clear=False), \
             mock.patch.object(vnc_guard, "_read_live_guard_pid", return_value=None), \
             mock.patch.object(vnc_guard, "_has_live_loop", return_value=False), \
             mock.patch.object(vnc_guard.os.path, "isfile", return_value=True), \
             mock.patch.object(vnc_guard.pth_settings, "spawn_detached", side_effect=lambda cmd, **_kw: spawned.append(cmd)):
            self.assertTrue(vnc_guard.ensure_guard_running("/opt/pi5-touch-home/vnc_guard.py"))
        self.assertEqual(len(spawned), 1)
        self.assertEqual(spawned[0][:2], ["sh", "-c"])
        self.assertIn("while kill -0", spawned[0][2])
        self.assertIn("75", spawned[0][2])

    @unittest.skipUnless(sys.platform.startswith("linux"), "sh hurok teszt Linuxon")
    def test_supervisor_loop_restarts_on_crash_and_exits_on_75(self):
        import subprocess
        import vnc_guard

        with tempfile.TemporaryDirectory() as d:
            fake_guard = os.path.join(d, "fake_guard.py")
            cnt_file = os.path.join(d, "count.txt")
            with open(fake_guard, "w", encoding="utf-8") as f:
                f.write(
                    "import sys\n"
                    f"p = {cnt_file!r}\n"
                    "n = int(open(p).read()) if __import__('os').path.exists(p) else 0\n"
                    "n += 1\n"
                    "open(p, 'w').write(str(n))\n"
                    "sys.exit(1 if n == 1 else 75)\n"
                )
            cmd = vnc_guard.supervisor_loop_cmd(fake_guard).replace("d=2;", "d=0;")
            env = dict(os.environ, LABWC_PID=str(os.getpid()))
            r = subprocess.run(["sh", "-c", cmd], env=env, timeout=5)
            self.assertEqual(r.returncode, 0)
            self.assertEqual(open(cnt_file, encoding="utf-8").read().strip(), "2")


class TestUnifiedStatusSource(unittest.TestCase):
    """6. pont: a Kezdőlap a sáv D-Bus állapotjelzéseit használja (0 nmcli/bluetoothctl poll)."""

    def test_bar_status_snapshot_includes_ssid_bt_names_and_radios(self):
        import bar_status

        self.assertTrue(hasattr(bar_status, "decode_ssid"), "hiányzik a bar_status.decode_ssid")
        self.assertEqual(bar_status.decode_ssid(list(b"TesztHalo")), "TesztHalo")
        self.assertEqual(bar_status.decode_ssid(b"Teszt_5G"), "Teszt_5G")
        self.assertIsNone(bar_status.decode_ssid(b""))

        changes = []
        st = bar_status.Status(lambda: changes.append(st.snapshot()))
        self.assertTrue(hasattr(st, "snapshot"), "hiányzik a bar_status.Status.snapshot()")

        # NM + WiFi AP szimuláció (SSID + jelerősség + rádió)
        st._nm_up = True
        st._root = {"PrimaryConnectionType": "802-11-wireless", "WirelessEnabled": True}
        st._dev_path = "/dev/wifi0"
        st._dev = {"State": bar_status.CONNECTED}
        st._ap_path = "/ap/1"
        st._ap_props("/ap/1", {"Ssid": list(b"KonyhaNet"), "Strength": 78})
        snap = st.snapshot()
        self.assertEqual(snap["wifi_ssid"], "KonyhaNet")
        self.assertEqual(snap["wifi_signal"], 78)
        self.assertIs(snap["wifi_on"], True)
        self.assertIs(snap["wired"], False)

        # BlueZ adapter + csatlakozott eszköz
        st._bt_up = True
        st._bt_apply_objects({
            "/org/bluez/hci0": {bar_status.ADAPTER1: {"Powered": True}},
            "/org/bluez/hci0/dev_1": {bar_status.DEV1: {"Connected": True, "Alias": "Hangszoro"}},
            "/org/bluez/hci0/dev_2": {bar_status.DEV1: {"Connected": False, "Alias": "Masik"}},
        })
        snap = st.snapshot()
        self.assertIs(snap["bt_on"], True)
        self.assertEqual(snap["bt_names"], ["Hangszoro"])
        self.assertTrue(st.bt)

        # WiFi kikapcsolása -> azonnal None SSID és wifi_on=False
        st._root["WirelessEnabled"] = False
        st._dev["State"] = 30
        st._sync()
        snap = st.snapshot()
        self.assertIsNone(snap["wifi_ssid"])
        self.assertIs(snap["wifi_on"], False)

    def test_bar_host_forwards_status_and_clears_on_disconnect(self):
        import bar_link

        got = []
        host = bar_link.BarHost(None, lambda *_: None, lambda: None, lambda *_: None)
        self.assertTrue(hasattr(host, "on_status"), "hiányzik a BarHost.on_status")
        host.on_status = got.append
        host._line(json.dumps({"status": {"nm_up": True, "wifi_ssid": "Halo", "wifi_signal": 70}}))
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["wifi_ssid"], "Halo")
        self.assertTrue(host.has_status)

    def test_launcher_poll_status_skips_nmcli_and_btctl_when_bar_status_live(self):
        from test_round5_threading import _load_class_methods
        import net_model
        import netops
        import topbar

        spawned = []
        env = {
            "time": time, "os": os, "pth_netops": netops, "pth_topbar": topbar,
            "run_async": lambda cmd, done, *_a: spawned.append(cmd),
            "SETTINGS": {"audio": {}},
        }
        fns = _load_class_methods(
            "launcher.py", "Launcher",
            ["_bar_status_live", "_on_bar_status", "_poll_status"],
            env,
        )
        qs = types.SimpleNamespace(
            wifi_ssid=None, wifi_signal=0, wifi_enabled=False,
            bt_device="", bt_powered=False,
            is_visible=lambda: True, _sync_ui=mock.Mock(),
        )
        sf = types.SimpleNamespace(refresh_rail=mock.Mock(), impl=lambda _k: None)
        app = types.SimpleNamespace(
            bar=types.SimpleNamespace(linked=True, has_status=True),
            _bar_status={},
            stack=types.SimpleNamespace(get_visible_child_name=lambda: "home"),
            net=net_model.NetModel(None, None),
            _radio_on={"wifi": None, "bt": None},
            _radio_asked=set(),
            _wired=False,
            wifi_state=(None, 0),
            _bt_names=[],
            volume=50,
            audio_monitor=object(),
            vol_popover=types.SimpleNamespace(visible=False),
            quick_settings=qs,
            settings_frame=sf,
            set_wifi_state=mock.Mock(),
            set_bt_state=mock.Mock(),
            _sync_radio_pills=mock.Mock(),
            _vol_read=mock.Mock(),
            _poll_running_apps=mock.Mock(),
            _last_status_poll=0.0,
        )
        for name, fn in fns.items():
            setattr(app, name, types.MethodType(fn, app))

        with mock.patch.dict(os.environ, {"PTH_TEST": ""}, clear=False):
            app._on_bar_status({
                "nm_up": True, "wifi_ssid": "KonyhaNet", "wifi_signal": 80, "wifi_on": True, "wired": False,
                "bt_up": True, "bt_on": True, "bt_names": ["Hangszoro"],
            })
            self.assertTrue(app._bar_status_live())
            app.set_wifi_state.assert_called_once_with("KonyhaNet", 80, from_bus=True)
            app.set_bt_state.assert_called_once_with(["Hangszoro"], from_bus=True)
            qs._sync_ui.assert_called()

            # _poll_status nem indíthat nmcli-t és bluetoothctl-t!
            app._poll_status(force=True)
            self.assertEqual(spawned, [], f"nem lett volna szabad külső programot indítani: {spawned}")

    def test_status_source_reconnects_and_queries_once(self):
        """Ha a D-Bus vagy a sáv leáll és visszajön, újrakapcsolódik és egyszer lekérdezi az állapotot."""
        import bar_status

        st = bar_status.Status(lambda: None)
        calls = []
        st._call = lambda dest, path, iface, method, *_a, **_kw: calls.append((dest, method))
        st._schedule_reconnect = mock.Mock()
        st._nm_up = True
        st._bt_up = True
        st._on_bus_closed()
        self.assertFalse(st.snapshot()["nm_up"])
        self.assertFalse(st.snapshot()["bt_up"])
        st._schedule_reconnect.assert_called_once()

        # NM visszatér -> egyszeri állapotlekérdezés
        fake_glib = types.SimpleNamespace(Variant=lambda sig, val: (sig, val))
        with mock.patch.object(bar_status, "GLib", fake_glib):
            st._load_nm()
            self.assertTrue(st.snapshot()["nm_up"])
            self.assertTrue(any(d == bar_status.NM and m == "GetAll" for d, m in calls))
            self.assertTrue(any(d == bar_status.NM and m == "GetDevices" for d, m in calls))

            # BlueZ visszatér -> egyszeri állapotlekérdezés
            st._load_bt()
            self.assertTrue(st.snapshot()["bt_up"])
            self.assertTrue(any(d == bar_status.BLUEZ and m == "GetManagedObjects" for d, m in calls))


if __name__ == "__main__":
    unittest.main()
