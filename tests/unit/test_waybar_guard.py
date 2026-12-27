"""Egységtesztek a konfig nélküli / idegen waybar elleni védelemhez."""
import os
import shutil
import signal
import tempfile
import unittest

import _helpers
import display

REPO = _helpers.REPO
CONFIG_SH = os.path.join(REPO, "config.sh")
POST_UPDATE = os.path.join(_helpers.SRC, "post_update.py")
CHECK_SH = os.path.join(_helpers.SRC, "pi5-touch-home-check")
UNINSTALL_SH = os.path.join(_helpers.SRC, "pi5-touch-home-uninstall")
LIVE_SMOKE = os.path.join(REPO, "tests", "live_smoke.py")
if not os.path.isfile(LIVE_SMOKE):
    LIVE_SMOKE = os.path.join(REPO, "live_smoke.py")


class TestWaybarGuard(unittest.TestCase):
    def test_is_own_waybar_cmdline(self):
        self.assertFalse(display.is_own_waybar_cmdline([]))
        self.assertFalse(display.is_own_waybar_cmdline(["waybar"]))
        self.assertFalse(display.is_own_waybar_cmdline(["/usr/bin/waybar"]))
        self.assertFalse(display.is_own_waybar_cmdline(
            ["waybar", "-c", "/etc/xdg/waybar/config.jsonc", "-s", "/etc/xdg/waybar/style.css"]
        ))
        self.assertFalse(display.is_own_waybar_cmdline(
            ["waybar", "-c", "/home/u/.config/pi5-touch-home/waybar/config.jsonc"]
        ))
        self.assertTrue(display.is_own_waybar_cmdline([
            "waybar",
            "-c", "/home/u/.config/pi5-touch-home/waybar/config.jsonc",
            "-s", "/home/u/.config/pi5-touch-home/waybar/style.css",
        ]))
        self.assertTrue(display.is_own_waybar_cmdline([
            "/usr/bin/waybar",
            "--config=/opt/pi5-touch-home/waybar/config.jsonc",
            "--style=/opt/pi5-touch-home/waybar/style.css",
        ]))

    def _make_fake_proc(self, root, entries):
        for pid, args in entries.items():
            d = os.path.join(root, str(pid))
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "cmdline"), "wb") as f:
                f.write(b"\x00".join(a.encode("utf-8") for a in args) + b"\x00")

    def test_find_stop_foreign_and_reload_waybar(self):
        tmp = tempfile.mkdtemp(prefix="pth-wb-guard-")
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        self._make_fake_proc(tmp, {
            101: ["/usr/bin/waybar"],
            102: ["waybar", "-c", "/etc/xdg/waybar/config.jsonc"],
            103: ["waybar", "-c", "/home/u/.config/pi5-touch-home/waybar/config.jsonc",
                  "-s", "/home/u/.config/pi5-touch-home/waybar/style.css"],
            104: ["python3", "/opt/pi5-touch-home/launcher.py"],
        })
        uid = os.stat(tmp).st_uid      # Windowson 0
        procs = display.find_waybar_processes(uid=uid, proc_dir=tmp)
        self.assertEqual([(p[0], p[1]) for p in procs], [(101, False), (102, False), (103, True)])

        signals = []

        def fake_kill(pid, sig):
            signals.append((pid, sig))

        stopped = display.stop_foreign_waybars(uid=uid, proc_dir=tmp, kill_fn=fake_kill)
        self.assertEqual(stopped, [101, 102])
        self.assertEqual(signals, [(101, signal.SIGTERM), (102, signal.SIGTERM)])

        signals.clear()
        display.reload_waybar(uid=uid, proc_dir=tmp, kill_fn=fake_kill)
        usr2 = getattr(signal, "SIGUSR2", 12)
        self.assertEqual(signals, [
            (101, signal.SIGTERM),
            (102, signal.SIGTERM),
            (103, usr2),
        ])

    def test_scripts_mask_waybar_service_and_check_own_config(self):
        with open(CONFIG_SH, encoding="utf-8") as f:
            cfg = f.read()
        with open(POST_UPDATE, encoding="utf-8") as f:
            pu = f.read()
        with open(CHECK_SH, encoding="utf-8") as f:
            chk = f.read()
        with open(UNINSTALL_SH, encoding="utf-8") as f:
            un = f.read()
        with open(LIVE_SMOKE, encoding="utf-8") as f:
            ls = f.read()

        self.assertIn("ln -sfn /dev/null /etc/systemd/user/waybar.service", cfg)
        with open(os.path.join(os.path.dirname(POST_UPDATE), "bar-run.sh"), encoding="utf-8") as f:
            run = f.read()
        self.assertIn('waybar -c "$w/config.jsonc" -s "$w/style.css"', run)
        self.assertIn("stop_foreign_waybars", run)
        self.assertNotRegex(cfg, r"(?m)^sh -c .*waybar -c", "a sávot csak a felügyelője indíthatja")
        self.assertIn("pi5-touch-home-bar.service", cfg)
        self.assertIn('systemctl --user stop waybar.service', cfg)
        self.assertIn('"waybar.service"', pu)
        self.assertIn("/etc/systemd/user/waybar.service", chk)
        self.assertIn("find_waybar_processes", chk)
        self.assertIn("rm -f /etc/systemd/user/waybar.service", un)
        self.assertIn("def check_waybar_process():", ls)
        self.assertGreaterEqual(ls.count("check_waybar_process()"), 3)


if __name__ == "__main__":
    unittest.main()
