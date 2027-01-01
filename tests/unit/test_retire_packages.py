"""Kivezetett csomagok levétele (src/retire_packages.py) hamis csomagkezelővel."""
import gzip
import os
import sys
import tempfile
import unittest

import _helpers

sys.path.insert(0, _helpers.SRC)
import retire_packages as rp  # noqa: E402

OURS = "apt-get -o DPkg::Lock::Timeout=900 -y install {}"


def entry(date, cmd, **fields):
    return f"Start-Date: {date}\nCommandline: {cmd}\n" + "".join(f"{k}: {v}\n" for k, v in fields.items()) + \
        f"End-Date: {date}\n"


class FakeApt:
    """dpkg-query és apt-get: a telepített csomagok és a hívások."""

    def __init__(self, **pkgs):
        self.pkgs = {n.replace("_", "-"): dict({"st": "install ok installed", "needs": "", "prov": ""}, **p)
                     for n, p in pkgs.items()}
        self.calls, self.extra, self.fail, self.files = [], [], None, "/usr/bin/regi\n"

    def __call__(self, cmd, timeout=60):
        self.calls.append(cmd)
        if cmd[:2] == ["dpkg-query", "-W"]:
            return 0, "".join(f"{n}\t{p['st']}\t{p['needs']}\t{p['prov']}\n" for n, p in self.pkgs.items())
        if cmd[0] == "dpkg-query":
            return 0, self.files
        pkg = cmd[-1]
        if "-s" in cmd:
            return 0, "".join(f"Remv {n} [1.0]\n" for n in [*self.extra, pkg])
        if self.fail:
            return 100, self.fail
        del self.pkgs[pkg]
        return 0, ""

    def changes(self):
        return [c[-1] for c in self.calls if c[0] == "apt-get" and "-s" not in c]


class TestRetire(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.logs, self.proc = os.path.join(self.dir, "apt"), os.path.join(self.dir, "proc")
        os.makedirs(self.logs)
        os.makedirs(self.proc)
        self.record = os.path.join(self.dir, "installed-packages")
        self.log(entry("2026-12-21  12:28:57", OURS.format("regi labwc"), Install="regi:arm64 (1.0), labwc:arm64 (2)"))

    def log(self, text, name="history.log"):
        with open(os.path.join(self.logs, name), "a", encoding="utf-8") as f:
            f.write("\n" + text)

    def go(self, apt, change=True, wanted=()):
        return rp.process(["regi"], list(wanted), self.record, change, apt, self.logs, self.proc)

    def kept(self, apt, why):
        res = self.go(apt)
        self.assertEqual([(r[0], r[1]) for r in res], [("regi", "kept")])
        self.assertIn(why, res[0][2])
        self.assertEqual(apt.changes(), [])

    def test_ours_is_removed_and_the_second_run_does_nothing(self):
        with open(self.record, "w", encoding="utf-8") as f:
            f.write("labwc\nregi\n")
        apt = FakeApt(regi={}, labwc={})
        self.assertEqual(self.go(apt), [("regi", "removed", "levéve")])
        self.assertEqual(rp.read_list(self.record), ["labwc"])
        apt.calls.clear()
        self.assertEqual(self.go(apt), [])
        self.assertEqual([c[:2] for c in apt.calls], [["dpkg-query", "-W"]])

    def test_not_installed(self):
        for apt in (FakeApt(labwc={}), FakeApt(regi={"st": "deinstall ok config-files"})):
            self.assertEqual(self.go(apt), [])

    def test_used_by_another_package(self):
        for needs in ("libc6 (>= 2.38), regi (>= 1)", "masik | regi:any", "virtualis"):
            self.kept(FakeApt(regi={"prov": "virtualis (= 1)"}, waydroid={"needs": needs}), "használja: waydroid")
        self.kept(FakeApt(regi={}, waydroid={"needs": "regi", "st": "hold ok installed"}), "használja")
        self.assertEqual(self.go(FakeApt(regi={}, x={"needs": "regi-extra"}))[0][1], "removed")

    def test_owner_installed_it(self):
        self.log(entry("2026-12-25  10:00:00", "apt install regi", Install="regi:arm64 (1.0)"))
        self.kept(FakeApt(regi={}), "nem a telepítőnk")

    def test_owner_asked_for_it_by_name_later(self):
        self.log(entry("2026-12-25  10:00:00", "apt install regi=1.0 mas", Install="mas:arm64 (1.0)"))
        self.kept(FakeApt(regi={}), "nem a telepítőnk")

    def test_owner_removed_then_put_it_back(self):
        self.log(entry("2026-12-25  10:00:00", "apt remove regi", Remove="regi:arm64 (1.0)"))
        with open(self.record, "w", encoding="utf-8") as f:
            f.write("regi\n")
        self.kept(FakeApt(regi={}), "nem állapítható meg")      # dpkg -i: nincs róla bejegyzés

    def test_unknown_origin_stays_but_our_record_is_enough(self):
        os.remove(os.path.join(self.logs, "history.log"))
        self.kept(FakeApt(regi={}), "nem állapítható meg")
        with open(self.record, "w", encoding="utf-8") as f:
            f.write("regi\n")
        self.assertEqual(self.go(FakeApt(regi={}))[0][1], "removed")

    def test_rotated_logs_are_read_in_time_order(self):
        os.remove(os.path.join(self.logs, "history.log"))
        with gzip.open(os.path.join(self.logs, "history.log.2.gz"), "wt", encoding="utf-8") as f:
            f.write(entry("2026-11-01  09:00:00", "apt install regi", Install="regi:arm64 (1.0)"))
        self.log(entry("2026-12-01  09:00:00", "apt remove regi", Remove="regi:arm64 (1.0)")
                 + "\n" + entry("2026-12-02  09:00:00", OURS.format("regi"), Install="regi:arm64 (1.0, automatic)"),
                 "history.log.1")
        self.assertEqual(self.go(FakeApt(regi={}))[0][1], "removed")

    def test_locked_or_broken_package_manager_is_retried_next_time(self):
        apt = FakeApt(regi={})
        for out, why in (("E: Could not get lock /var/lib/dpkg/lock-frontend", "foglalt"), ("E: bármi", "hibát adott")):
            apt.fail = out
            res = self.go(apt)
            self.assertEqual(res[0][1], "failed")
            self.assertIn(why, res[0][2])
        apt.fail = None
        self.assertEqual(self.go(apt)[0][1], "removed")

    def test_unreadable_package_list_changes_nothing(self):
        res = rp.process(["regi"], [], self.record, True, lambda c, timeout=60: (1, ""), self.logs, self.proc)
        self.assertEqual(res[0][1], "failed")

    def test_simulation_touching_more_keeps_it(self):
        apt = FakeApt(regi={})
        apt.extra = ["waydroid"]
        self.kept(apt, "mást is érintene")

    def test_held_package_stays(self):
        self.kept(FakeApt(regi={"st": "hold ok installed"}), "rögzítve")

    @_helpers.posix_only("symlink kell hozzá")
    def test_running_program_keeps_it(self):
        os.makedirs(os.path.join(self.proc, "42"))
        os.symlink("/usr/bin/regi", os.path.join(self.proc, "42", "exe"))
        self.kept(FakeApt(regi={}), "fut belőle")

    def test_status_changes_nothing_and_wanted_package_is_left_alone(self):
        apt = FakeApt(regi={})
        self.assertEqual(self.go(apt, change=False)[0][1], "removable")
        self.assertEqual(self.go(apt, wanted=["regi"]), [])
        self.assertEqual(apt.changes(), [])


class TestLists(unittest.TestCase):
    def test_retired_and_wanted_lists_do_not_overlap(self):
        root = os.path.dirname(_helpers.SRC)
        wanted = rp.read_list(os.path.join(root, "packages.txt"))
        retired = rp.read_list(os.path.join(root, "packages-retired.txt"))
        self.assertTrue(wanted and retired)
        self.assertEqual(set(wanted) & set(retired), set())

    def test_installers_use_the_recognised_command(self):
        """A telepítő apt-parancsát az apt naplójából is fel kell ismerni."""
        root = os.path.dirname(_helpers.SRC)
        with open(os.path.join(root, "config.sh"), encoding="utf-8") as f:
            cmds = [ln.strip().removeprefix("if ! ") for ln in f if "-y install" in ln and "apt-get" in ln]
        self.assertEqual(len(cmds), 2)
        for c in cmds:
            self.assertRegex(c, rp.OUR_INSTALL)
        with open(os.path.join(root, "setup.sh"), encoding="utf-8") as f:
            s = f.read()
        self.assertIn("APT_LOCK_WAIT=(-o DPkg::Lock::Timeout=900)", s)
        self.assertIn('apt-get "${APT_LOCK_WAIT[@]}" -y install $PKGS', s)


if __name__ == "__main__":
    unittest.main()
