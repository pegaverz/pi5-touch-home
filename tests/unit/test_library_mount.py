"""B-01: library_mount.py biztonsági és viselkedési egységtesztek."""

from __future__ import annotations

import errno
import io
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest import mock

import _helpers

SRC = _helpers.SRC
if SRC not in sys.path:
    sys.path.insert(0, SRC)

import library_mount as lm  # noqa: E402


class _FakeMountOps:
    """Rendszerhívás-szimulátor mountinfo fájllal (root nélkül fut)."""

    def __init__(self, mountinfo_path: str, *, src_dev: str, src_root: str, src_fstype: str = "ext4"):
        self.mountinfo_path = mountinfo_path
        self.src_dev = src_dev
        self.src_root = src_root
        self.src_fstype = src_fstype
        self.calls: list[tuple] = []
        self.fail_idmap: OSError | None = None
        self.fail_tmpfs: OSError | None = None
        self.fail_umount: dict[str, OSError] = {}
        self.simulate_rename_to: str | None = None
        self.simulate_ssh_propagation: str | None = None
        self._next_fd = 900
        self._trees: dict[int, dict] = {}
        self._next_mnt_id = 500
        self._fd_mnt_id: dict[int, int] = {}

    def _read_lines(self) -> list[str]:
        with open(self.mountinfo_path, encoding="utf-8") as f:
            return [ln.rstrip("\n") for ln in f if ln.strip()]

    def _write_lines(self, lines: list[str]) -> None:
        with open(self.mountinfo_path, "w", encoding="utf-8", newline="\n") as f:
            for ln in lines:
                f.write(ln + "\n")

    def _alloc_fd(self, meta: dict) -> int:
        # Valódi (duplikált /dev/null) fd, hogy os.open(..., dir_fd=ot_fd) / os.close működjön
        fd = os.open(meta.get("path", "."), os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        self._trees[fd] = meta
        return fd

    def get_mount_id(self, fd: int) -> int | None:
        return self._fd_mnt_id.get(fd)

    def open_tree_clone(self, src_fd: int) -> int:
        self.calls.append(("open_tree_clone", src_fd))
        fd = os.dup(src_fd)
        self._trees[fd] = {"kind": "tree", "private": False, "idmapped": False, "has_ssh_tmpfs": False}
        return fd

    def set_private(self, tree_fd: int) -> None:
        self.calls.append(("set_private", tree_fd))
        self._trees[tree_fd]["private"] = True

    def set_idmap(self, tree_fd: int, uid_u: int, gid_u: int) -> None:
        self.calls.append(("set_idmap", tree_fd, uid_u, gid_u))
        if self.fail_idmap is not None:
            raise self.fail_idmap
        self._trees[tree_fd]["idmapped"] = True

    def create_ssh_hide_tmpfs(self) -> int:
        self.calls.append(("create_ssh_hide_tmpfs",))
        if self.fail_tmpfs is not None:
            raise self.fail_tmpfs
        fd = os.open(os.devnull, os.O_RDONLY | os.O_CLOEXEC)
        self._trees[fd] = {"kind": "ssh_tmpfs"}
        return fd

    def move_mount_fd(self, from_fd: int, to_fd: int) -> None:
        self.calls.append(("move_mount_fd", from_fd, to_fd))
        meta = self._trees.get(from_fd, {})
        if meta.get("kind") == "ssh_tmpfs":
            # Detached ot_fd/SSH esetén csak a belső jelzőt állítjuk
            parent_meta = None
            for m in self._trees.values():
                if m.get("kind") == "tree" and not m.get("attached"):
                    parent_meta = m
                    break
            if parent_meta is not None:
                parent_meta["has_ssh_tmpfs"] = True
                return
            # Meglévő csatolásra: azonnal beírjuk a mountinfo-ba
            target_path = os.readlink(f"/proc/self/fd/{to_fd}") if os.path.isdir(f"/proc/self/fd/{to_fd}") else None
            if target_path is not None:
                lines = self._read_lines()
                mid = self._next_mnt_id
                self._next_mnt_id += 1
                lines.append(
                    f"{mid} 500 0:99 / {target_path} ro,nosuid,nodev,noexec shared:900 - "
                    f"tmpfs {lm.SSH_HIDE_SRC} ro,size=4k,mode=555"
                )
                if self.simulate_ssh_propagation:
                    mid2 = self._next_mnt_id
                    self._next_mnt_id += 1
                    lines.append(
                        f"{mid2} 1 0:99 / {self.simulate_ssh_propagation} ro,nosuid,nodev,noexec shared:1 - "
                        f"tmpfs {lm.SSH_HIDE_SRC} ro,size=4k,mode=555"
                    )
                self._write_lines(lines)
            return

        if meta.get("kind") == "tree":
            meta["attached"] = True
            target_path = self.simulate_rename_to or self._resolve_target_path(to_fd)
            lines = self._read_lines()
            lib_mid = self._next_mnt_id
            self._next_mnt_id += 1
            opts = "rw,relatime,idmapped" if meta.get("idmapped") else "rw,relatime"
            prop = "shared:800" if meta.get("private") else "shared:1"
            lines.append(
                f"{lib_mid} 1 {self.src_dev} {self.src_root} {target_path} {opts} {prop} - "
                f"{self.src_fstype} /dev/sda2 rw"
            )
            if meta.get("has_ssh_tmpfs"):
                ssh_mid = self._next_mnt_id
                self._next_mnt_id += 1
                lines.append(
                    f"{ssh_mid} {lib_mid} 0:99 / {target_path}/SSH ro,nosuid,nodev,noexec shared:801 - "
                    f"tmpfs {lm.SSH_HIDE_SRC} ro,size=4k,mode=555"
                )
            if self.simulate_ssh_propagation:
                p_mid = self._next_mnt_id
                self._next_mnt_id += 1
                lines.append(
                    f"{p_mid} 1 0:99 / {self.simulate_ssh_propagation} ro,nosuid,nodev,noexec shared:1 - "
                    f"tmpfs {lm.SSH_HIDE_SRC} ro,size=4k,mode=555"
                )
            self._write_lines(lines)
            self._fd_mnt_id[from_fd] = lib_mid
            self._fd_mnt_id[to_fd] = lib_mid

    def _resolve_target_path(self, fd: int) -> str:
        # Csak teszt-szimulációban: a tesztben átadott expected_target
        if hasattr(self, "target_path_hint"):
            return self.target_path_hint
        return f"/proc/self/fd/{fd}"

    def umount_at(self, parent_fd: int, name: str) -> None:
        self.calls.append(("umount_at", name))
        if name in self.fail_umount:
            raise self.fail_umount[name]
        lines = self._read_lines()
        kept = []
        removed = False
        for ln in lines:
            parts = ln.split(" ")
            mp = lm._unescape_mountinfo(parts[4]) if len(parts) > 4 else ""
            if mp.endswith("/" + name) and not removed:
                # A legfelső egyezőt távolítjuk el (az utolsó matching lenne, itt a tesztlistában 1 db van)
                removed = True
                continue
            kept.append(ln)
        if not removed:
            raise OSError(errno.EINVAL, "not mounted", name)
        self._write_lines(kept)


@unittest.skipUnless(hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY"), "POSIX dir_fd szükséges")
class TestLibraryMountSecurity(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pth-b01-"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.home = os.path.join(self.tmp, "home", "u1")
        self.lib = os.path.join(self.home, "Könyvtár")
        self.media0 = os.path.join(self.home, ".local", "share", "waydroid", "data", "media", "0")
        self.target = os.path.join(self.media0, "Könyvtár")
        self.evil = os.path.join(self.tmp, "evil")
        os.makedirs(self.evil)
        os.makedirs(self.media0)
        os.makedirs(os.path.join(self.lib, "SSH"))
        self.uid = os.getuid()
        self.gid = os.getgid()
        self.mi = os.path.join(self.tmp, "mountinfo")
        self.src_dev = "8:2"
        self.src_root = self.lib
        with open(self.mi, "w", encoding="utf-8") as f:
            f.write(f"1 0 {self.src_dev} / / rw,noatime shared:1 - ext4 /dev/sda2 rw\n")
        self.ops = _FakeMountOps(self.mi, src_dev=self.src_dev, src_root=self.src_root)
        self.ops.target_path_hint = self.target
        self._real_fstat = os.fstat
        self._lib_stat = os.stat(self.lib)

    def _fstat_with_virtual_mount(self, fd: int):
        # Szimulálja, hogy a csatolás után a media/0/Könyvtár fd-je a ~/Könyvtár inode-ra mutat
        try:
            link = os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            link = ""
        if link == self.target and lm.find_mount_at(lm.read_mountinfo(self.mi), self.target) is not None:
            return self._lib_stat
        return self._real_fstat(fd)

    def _run_mount(self) -> tuple[int, str]:
        buf = io.StringIO()
        with mock.patch("os.fstat", side_effect=self._fstat_with_virtual_mount), redirect_stderr(buf):
            rc = lm.cmd_mount(self.home, self.uid, self.gid, mountinfo_path=self.mi, ops=self.ops)
        return rc, buf.getvalue()

    def _run_umount(self) -> tuple[int, str]:
        buf = io.StringIO()
        with redirect_stderr(buf):
            rc = lm.cmd_umount(self.home, self.uid, mountinfo_path=self.mi, ops=self.ops)
        return rc, buf.getvalue()

    def test_mountinfo_unescape_and_source_resolve(self) -> None:
        text = (
            "1 0 8:2 / / rw,noatime shared:1 - ext4 /dev/sda2 rw\n"
            "2 1 8:2 /home/u1/Könyvtár /mnt/a\\040b\\134040 rw,idmapped shared:9 - ext4 /dev/sda2 rw\n"
            "3 2 0:99 / /mnt/a\\040b\\134040/SSH ro,nosuid,nodev,noexec - tmpfs pi5-touch-home-ssh-hidden ro\n"
        )
        entries = lm.parse_mountinfo_text(text)
        self.assertEqual(len(entries), 3)
        self.assertEqual(entries[1].mountpoint, "/mnt/a b\\040")
        self.assertTrue(entries[1].is_idmapped)
        self.assertEqual(entries[1].shared_group, "shared:9")
        self.assertTrue(lm.is_our_ssh_hide_mount(entries[2]))
        src = lm.resolve_expected_source(entries, "/home/u1/Könyvtár")
        self.assertEqual(src, ("8:2", "/home/u1/Könyvtár", "ext4", "shared:1"))

    def test_symlink_in_every_intermediate_component_rejected(self) -> None:
        components = [
            (".local",),
            (".local", "share"),
            (".local", "share", "waydroid"),
            (".local", "share", "waydroid", "data"),
            (".local", "share", "waydroid", "data", "media"),
            (".local", "share", "waydroid", "data", "media", "0"),
            (".local", "share", "waydroid", "data", "media", "0", "Könyvtár"),
            ("Könyvtár",),
            ("Könyvtár", "SSH"),
        ]
        for parts in components:
            with self.subTest(parts=parts):
                p = os.path.join(self.home, *parts)
                bak = p + ".bak"
                os.makedirs(p, exist_ok=True)
                os.rename(p, bak)
                os.symlink(self.evil, p)
                try:
                    self.ops.calls.clear()
                    rc, err = self._run_mount()
                    self.assertEqual(rc, lm.RC_FAILED, f"symlink elfogadva: {parts}")
                    self.assertTrue(err.strip())
                    self.assertFalse(any(c[0] == "move_mount_fd" for c in self.ops.calls))
                    if parts[0] == ".local" and len(parts) <= 6:
                        rc_u, _ = self._run_umount()
                        self.assertEqual(rc_u, lm.RC_FAILED)
                finally:
                    os.unlink(p)
                    os.rename(bak, p)

    def test_missing_media0_returns_absent(self) -> None:
        shutil.rmtree(os.path.join(self.home, ".local"))
        rc, err = self._run_mount()
        self.assertEqual(rc, lm.RC_ABSENT)
        self.assertEqual(err, "")
        rc_u, _ = self._run_umount()
        self.assertEqual(rc_u, lm.RC_OK)

    def test_mount_idempotent_and_double_umount(self) -> None:
        rc, err = self._run_mount()
        self.assertEqual(rc, lm.RC_OK, err)
        entries = lm.read_mountinfo(self.mi)
        self.assertIsNotNone(lm.find_mount_at(entries, self.target))
        self.assertIsNotNone(lm.find_mount_at(entries, self.target + "/SSH"))
        self.assertIsNone(lm.find_mount_at(entries, self.lib + "/SSH"))
        # Sorrend: open_tree -> set_private -> set_idmap -> create_ssh_hide_tmpfs -> move_mount(ssh) -> move_mount(lib)
        names = [c[0] for c in self.ops.calls]
        self.assertLess(names.index("set_private"), names.index("set_idmap"))
        self.assertLess(names.index("create_ssh_hide_tmpfs"), names.index("move_mount_fd"))
        self.assertEqual(names.count("move_mount_fd"), 2)

        # Kétszeri csatolás: nincs dupla mount
        self.ops.calls.clear()
        rc2, err2 = self._run_mount()
        self.assertEqual(rc2, lm.RC_OK, err2)
        self.assertFalse(any(c[0] == "move_mount_fd" for c in self.ops.calls))

        # Leválasztás: előbb SSH, aztán Könyvtár
        self.ops.calls.clear()
        rc_u1, err_u1 = self._run_umount()
        self.assertEqual(rc_u1, lm.RC_OK, err_u1)
        self.assertEqual([c for c in self.ops.calls if c[0] == "umount_at"], [("umount_at", "SSH"), ("umount_at", "Könyvtár")])
        self.assertIsNone(lm.find_mount_at(lm.read_mountinfo(self.mi), self.target))

        # Kétszeri leválasztás: tiszta RC_OK
        self.ops.calls.clear()
        rc_u2, _ = self._run_umount()
        self.assertEqual(rc_u2, lm.RC_OK)
        self.assertEqual(self.ops.calls, [])

    def test_foreign_mount_at_target_never_unmounted(self) -> None:
        with open(self.mi, "a", encoding="utf-8") as f:
            f.write(f"50 1 8:9 /other {self.target} rw,relatime shared:5 - ext4 /dev/sdb1 rw\n")
        rc, err = self._run_mount()
        self.assertEqual(rc, lm.RC_FAILED)
        self.assertIn("idegen csatolás", err)
        self.assertFalse(any(c[0] == "umount_at" for c in self.ops.calls))

        rc_u, err_u = self._run_umount()
        self.assertEqual(rc_u, lm.RC_FAILED)
        self.assertIn("idegen csatolás", err_u)
        self.assertFalse(any(c[0] == "umount_at" for c in self.ops.calls))

    def test_foreign_mount_at_ssh_never_unmounted(self) -> None:
        with open(self.mi, "a", encoding="utf-8") as f:
            f.write(f"50 1 {self.src_dev} {self.src_root} {self.target} rw,idmapped shared:800 - ext4 /dev/sda2 rw\n")
            f.write(f"51 50 0:77 / {self.target}/SSH rw,nosuid - tmpfs other-src rw\n")
        rc, err = self._run_mount()
        self.assertEqual(rc, lm.RC_FAILED)
        self.assertIn("idegen csatolás", err)
        self.assertFalse(any(c[0] == "umount_at" for c in self.ops.calls))

        rc_u, err_u = self._run_umount()
        self.assertEqual(rc_u, lm.RC_FAILED)
        self.assertIn("idegen csatolás", err_u)
        self.assertFalse(any(c[0] == "umount_at" for c in self.ops.calls))

    def test_unsupported_idmap_fails_safely_without_bindfs_or_plain_bind(self) -> None:
        self.ops.fail_idmap = OSError(errno.EOPNOTSUPP, "not supported")
        rc, err = self._run_mount()
        self.assertEqual(rc, lm.RC_FAILED)
        self.assertIn("bindfs", err)
        self.assertFalse(any(c[0] == "move_mount_fd" for c in self.ops.calls))
        self.assertIsNone(lm.find_mount_at(lm.read_mountinfo(self.mi), self.target))

    def test_ssh_hide_failure_never_attaches_library(self) -> None:
        self.ops.fail_tmpfs = OSError(errno.EPERM, "denied")
        rc, err = self._run_mount()
        self.assertEqual(rc, lm.RC_FAILED)
        self.assertIn("nem rejthető el", err)
        self.assertFalse(any(c[0] == "move_mount_fd" for c in self.ops.calls))
        self.assertIsNone(lm.find_mount_at(lm.read_mountinfo(self.mi), self.target))

    def test_rename_race_during_mount_rolls_back_own_mount(self) -> None:
        moved = os.path.join(self.media0, "Könyvtár.moved")
        os.makedirs(os.path.join(moved, "SSH"), exist_ok=True)
        self.ops.simulate_rename_to = moved
        rc, err = self._run_mount()
        self.assertEqual(rc, lm.RC_FAILED)
        self.assertIn("leválasztva", err)
        self.assertIsNone(lm.find_mount_at(lm.read_mountinfo(self.mi), moved))
        self.assertIsNone(lm.find_mount_at(lm.read_mountinfo(self.mi), moved + "/SSH"))

    def test_ssh_propagation_leak_detected_and_rolled_back(self) -> None:
        self.ops.simulate_ssh_propagation = self.lib + "/SSH"
        rc, err = self._run_mount()
        self.assertEqual(rc, lm.RC_FAILED)
        self.assertIn("leválasztva", err)
        self.assertIsNone(lm.find_mount_at(lm.read_mountinfo(self.mi), self.target))

    def test_plain_bind_replaced_or_reported_plain_if_busy(self) -> None:
        with open(self.mi, "a", encoding="utf-8") as f:
            f.write(f"50 1 {self.src_dev} {self.src_root} {self.target} rw,relatime shared:800 - ext4 /dev/sda2 rw\n")
        # Foglalt plain bind -> RC_PLAIN
        self.ops.fail_umount["Könyvtár"] = OSError(errno.EBUSY, "busy")
        rc, err = self._run_mount()
        self.assertEqual(rc, lm.RC_PLAIN)
        self.assertIn("sima", err)
        # Szabad plain bind -> lecseréli biztonságos idmapped + SSH-rejtésre
        self.ops.fail_umount.clear()
        rc2, err2 = self._run_mount()
        self.assertEqual(rc2, lm.RC_OK, err2)
        entries = lm.read_mountinfo(self.mi)
        self.assertTrue(lm.find_mount_at(entries, self.target).is_idmapped)
        self.assertTrue(lm.is_our_ssh_hide_mount(lm.find_mount_at(entries, self.target + "/SSH")))

    def test_shared_legacy_idmapped_replaced_with_private(self) -> None:
        with open(self.mi, "a", encoding="utf-8") as f:
            f.write(f"50 1 {self.src_dev} {self.src_root} {self.target} rw,idmapped shared:1 - ext4 /dev/sda2 rw\n")
        rc, err = self._run_mount()
        self.assertEqual(rc, lm.RC_OK, err)
        entries = lm.read_mountinfo(self.mi)
        entry = lm.find_mount_at(entries, self.target)
        self.assertIsNotNone(entry)
        self.assertNotEqual(entry.shared_group, "shared:1")
        self.assertIsNotNone(lm.find_mount_at(entries, self.target + "/SSH"))

    def test_existing_library_permissions_and_contents_preserved(self) -> None:
        for sub in lm.LIBRARY_SUBDIRS:
            os.makedirs(os.path.join(self.lib, sub), exist_ok=True)
        pic_dir = os.path.join(self.lib, "Képek")
        sample = os.path.join(pic_dir, "foto.jpg")
        with open(sample, "wb") as f:
            f.write(b"PHOTO-DATA-12345")
        os.chmod(self.lib, 0o700)
        mode_before = stat.S_IMODE(os.stat(self.lib).st_mode)
        with mock.patch("os.fchown") as m_fchown, mock.patch("os.fchmod") as m_fchmod:
            rc, err = self._run_mount()
        self.assertEqual(rc, lm.RC_OK, err)
        # Meglévő ~/Könyvtár és almappák érintetlenek (sem fchown, sem fchmod nem futhat rájuk)
        self.assertEqual(stat.S_IMODE(os.stat(self.lib).st_mode), mode_before)
        with open(sample, "rb") as f:
            self.assertEqual(f.read(), b"PHOTO-DATA-12345")
        # Csak az újonnan létrejött media/0/Könyvtár kaphat fchown/fchmod hívást
        self.assertLessEqual(m_fchown.call_count, 1)
        self.assertEqual(m_fchmod.call_count, 1)


@unittest.skipUnless(_helpers.find_bash(), "nincs használható bash")
class TestRootHelperLibraryMountWrapper(unittest.TestCase):
    def test_shell_wrapper_maps_exit_codes_to_status(self) -> None:
        bash = _helpers.find_bash()
        root_sh = _helpers.posix(os.path.join(SRC, "pi5-touch-home-root"))
        with tempfile.TemporaryDirectory(prefix="pth-b01-sh-") as d:
            state = os.path.join(d, "state")
            os.makedirs(state)
            fake_helper = os.path.join(d, "library_mount.py")
            with open(fake_helper, "w", encoding="utf-8", newline="\n") as f:
                f.write("import os, sys\nsys.exit(int(os.environ['FAKE_RC']))\n")
            cases = [
                ("0", 0, "ok "),
                ("10", 0, None),
                ("11", 2, "plain "),
                ("2", 2, "failed "),
                ("1", 1, "failed "),
            ]
            for fake_rc, exp_rc, exp_prefix in cases:
                with self.subTest(fake_rc=fake_rc):
                    st_file = os.path.join(state, "android-library")
                    if os.path.exists(st_file):
                        os.unlink(st_file)
                    script = f"""
set -u
STATE='{_helpers.posix(state)}'
MOUNTINFO=/proc/self/mountinfo
LIB_MOUNT_HELPER='{_helpers.posix(fake_helper)}'
eval "$(sed -n '/^atomic_put() {{/,/^}}/p' '{root_sh}')"
eval "$(sed -n '/^android_library_status() {{/,/^}}/p' '{root_sh}')"
eval "$(sed -n '/^android_mount_library() {{/,/^}}/p' '{root_sh}')"
FAKE_RC='{fake_rc}' android_mount_library "$(id -un)" '{_helpers.posix(d)}'
"""
                    r = subprocess.run([bash, "-c", script], capture_output=True, text=True, timeout=10)
                    self.assertEqual(r.returncode, exp_rc, r.stderr)
                    if exp_prefix is None:
                        self.assertFalse(os.path.exists(st_file))
                    else:
                        with open(st_file, encoding="utf-8") as f:
                            content = f.read()
                        self.assertTrue(content.startswith(exp_prefix), content)


if __name__ == "__main__":
    unittest.main()
