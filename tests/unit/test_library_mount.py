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
        self.fail_umount_times: dict[str, list[OSError | None]] = {}
        self.simulate_rename_to: str | None = None
        self.simulate_ssh_propagation: str | None = None
        self.simulate_mount_owner: tuple[int, int] = (lm.MEDIA_RW_UID, lm.MEDIA_RW_GID)
        self.post_mount_owner: tuple[int, int] | None = None
        self.active_mount_owner: tuple[int, int] | None = None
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
        self._trees.setdefault(tree_fd, {})["private"] = True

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
            if meta.get("idmapped"):
                self.active_mount_owner = self.post_mount_owner or self.simulate_mount_owner
            else:
                self.active_mount_owner = None

    def _resolve_target_path(self, fd: int) -> str:
        # Csak teszt-szimulációban: a tesztben átadott expected_target
        if hasattr(self, "target_path_hint"):
            return self.target_path_hint
        return f"/proc/self/fd/{fd}"

    def umount_at(self, parent_fd: int, name: str) -> None:
        self.calls.append(("umount_at", name))
        seq = self.fail_umount_times.get(name)
        if seq:
            err = seq.pop(0)
            if err is not None:
                raise err
        if name in self.fail_umount:
            raise self.fail_umount[name]
        lines = self._read_lines()
        kept = []
        removed = False
        for ln in reversed(lines):
            parts = ln.split(" ")
            mp = lm._unescape_mountinfo(parts[4]) if len(parts) > 4 else ""
            if mp.endswith("/" + name) and not removed:
                removed = True
                continue
            kept.append(ln)
        kept.reverse()
        if not removed:
            raise OSError(errno.EINVAL, "not mounted", name)
        self._write_lines(kept)
        if name == lm.LIBRARY_NAME:
            self.active_mount_owner = None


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

    def _stat_with_owner(self, base: os.stat_result, uid: int, gid: int) -> os.stat_result:
        vals = list(base)
        vals[4] = uid
        vals[5] = gid
        return os.stat_result(vals)

    def _fstat_with_virtual_mount(self, fd: int):
        # Szimulálja, hogy a csatolás után a media/0/Könyvtár és /SSH fd-je a ~/Könyvtár inode-ra mutat,
        # idmapped csatolásnál pedig a leképezett tulajdonos látszik rajta.
        try:
            link = os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            link = ""
        if link == self.target:
            entry = lm.find_mount_at(lm.read_mountinfo(self.mi), self.target)
            if entry is not None:
                if entry.is_idmapped:
                    owner = self.ops.active_mount_owner or self.ops.simulate_mount_owner
                    return self._stat_with_owner(self._lib_stat, owner[0], owner[1])
                return self._lib_stat
        if link == self.target + "/SSH":
            entry = lm.find_mount_at(lm.read_mountinfo(self.mi), self.target)
            if entry is not None and lm.find_mount_at(lm.read_mountinfo(self.mi), self.target + "/SSH") is None:
                return self._real_fstat_path(os.path.join(self.lib, "SSH"))
        return self._real_fstat(fd)

    def _real_fstat_path(self, path: str) -> os.stat_result:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            return self._real_fstat(fd)
        finally:
            os.close(fd)

    def _run_mount(self, sleeps: list[float] | None = None) -> tuple[int, str]:
        buf = io.StringIO()
        sleep_fn = sleeps.append if sleeps is not None else (lambda _s: None)
        with mock.patch("os.fstat", side_effect=self._fstat_with_virtual_mount), redirect_stderr(buf):
            rc = lm.cmd_mount(
                self.home,
                self.uid,
                self.gid,
                mountinfo_path=self.mi,
                ops=self.ops,
                retry_sleep=sleep_fn,
            )
        return rc, buf.getvalue()

    def _run_umount(self, sleeps: list[float] | None = None) -> tuple[int, str]:
        buf = io.StringIO()
        sleep_fn = sleeps.append if sleeps is not None else (lambda _s: None)
        with mock.patch("os.fstat", side_effect=self._fstat_with_virtual_mount), redirect_stderr(buf):
            rc = lm.cmd_umount(
                self.home,
                self.uid,
                mountinfo_path=self.mi,
                ops=self.ops,
                retry_sleep=sleep_fn,
            )
        return rc, buf.getvalue()

    def _run_probe(self, runner) -> tuple[int, str]:
        buf = io.StringIO()
        with mock.patch("os.fstat", side_effect=self._fstat_with_virtual_mount), redirect_stderr(buf):
            rc = lm.cmd_probe(self.home, self.uid, self.gid, mountinfo_path=self.mi, probe_runner=runner)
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

    def test_idmap_mapping_direction_disk_to_media_rw(self) -> None:
        written: dict[str, bytes] = {}
        r1, w1 = os.pipe()
        r2, w2 = os.pipe()
        os.write(w1, b"1")
        pipes = [(r1, w1), (r2, w2)]

        class _FakeMapFile:
            def __init__(self, path: str):
                self.path = path

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

            def write(self, data: bytes):
                written[self.path] = data

        ns_fd = os.open(os.devnull, os.O_RDONLY | os.O_CLOEXEC)
        ops = object.__new__(lm.MountOps)
        with (
            mock.patch("os.pipe", side_effect=pipes),
            mock.patch("os.fork", return_value=4242),
            mock.patch("builtins.open", side_effect=lambda p, _m: _FakeMapFile(p)),
            mock.patch("os.open", return_value=ns_fd),
            mock.patch("os.waitpid", return_value=(4242, 0)),
        ):
            got = ops._create_idmap_userns_fd(1000, 1000)
        os.close(got)
        self.assertEqual(written["/proc/4242/uid_map"], b"0 0 1\n1000 1023 1\n")
        self.assertEqual(written["/proc/4242/gid_map"], b"0 0 1\n1000 1023 1\n")

    def test_post_mount_wrong_owner_rolls_back_and_fails(self) -> None:
        self.ops.post_mount_owner = (65534, 65534)
        rc, err = self._run_mount()
        self.assertEqual(rc, lm.RC_FAILED)
        self.assertIn("65534:65534", err)
        self.assertIn("leválasztva", err)
        entries = lm.read_mountinfo(self.mi)
        self.assertIsNone(lm.find_mount_at(entries, self.target))
        self.assertIsNone(lm.find_mount_at(entries, self.target + "/SSH"))

    def test_reversed_existing_idmapped_mount_replaced(self) -> None:
        os.makedirs(os.path.join(self.target, "SSH"), exist_ok=True)
        with open(self.mi, "a", encoding="utf-8") as f:
            f.write(f"50 1 {self.src_dev} {self.src_root} {self.target} rw,idmapped shared:800 - ext4 /dev/sda2 rw\n")
            f.write(
                f"51 50 0:99 / {self.target}/SSH ro,nosuid,nodev,noexec shared:801 - "
                f"tmpfs {lm.SSH_HIDE_SRC} ro,size=4k,mode=555\n"
            )
        self.ops.active_mount_owner = (65534, 65534)
        rc, err = self._run_mount()
        self.assertEqual(rc, lm.RC_OK, err)
        self.assertIn(("umount_at", "SSH"), self.ops.calls)
        self.assertIn(("umount_at", "Könyvtár"), self.ops.calls)
        self.assertIn("set_idmap", [c[0] for c in self.ops.calls])
        self.assertEqual(self.ops.active_mount_owner, (1023, 1023))
        entries = lm.read_mountinfo(self.mi)
        self.assertTrue(lm.find_mount_at(entries, self.target).is_idmapped)
        self.assertTrue(lm.is_our_ssh_hide_mount(lm.find_mount_at(entries, self.target + "/SSH")))

    def test_reversed_existing_idmapped_mount_busy_restores_ssh(self) -> None:
        os.makedirs(os.path.join(self.target, "SSH"), exist_ok=True)
        with open(self.mi, "a", encoding="utf-8") as f:
            f.write(f"50 1 {self.src_dev} {self.src_root} {self.target} rw,idmapped shared:800 - ext4 /dev/sda2 rw\n")
            f.write(
                f"51 50 0:99 / {self.target}/SSH ro,nosuid,nodev,noexec shared:801 - "
                f"tmpfs {lm.SSH_HIDE_SRC} ro,size=4k,mode=555\n"
            )
        self.ops.active_mount_owner = (65534, 65534)
        self.ops.fail_umount["Könyvtár"] = OSError(errno.EBUSY, "busy")
        sleeps: list[float] = []
        rc, err = self._run_mount(sleeps=sleeps)
        self.assertEqual(rc, lm.RC_FAILED)
        self.assertIn("65534:65534", err)
        self.assertIn("SSH-rejtés visszaállítva", err)
        self.assertEqual(len(sleeps), lm._UMOUNT_RETRY_COUNT - 1)
        entries = lm.read_mountinfo(self.mi)
        self.assertIsNotNone(lm.find_mount_at(entries, self.target))
        self.assertTrue(lm.is_our_ssh_hide_mount(lm.find_mount_at(entries, self.target + "/SSH")))

    def test_umount_busy_retries_and_restores_ssh_hide(self) -> None:
        rc, err = self._run_mount()
        self.assertEqual(rc, lm.RC_OK, err)
        os.makedirs(os.path.join(self.target, "SSH"), exist_ok=True)
        self.ops.calls.clear()
        self.ops.fail_umount["Könyvtár"] = OSError(errno.EBUSY, "busy")
        sleeps: list[float] = []
        rc_u, err_u = self._run_umount(sleeps=sleeps)
        self.assertEqual(rc_u, lm.RC_FAILED)
        self.assertIn("SSH-rejtés visszaállítva", err_u)
        self.assertEqual(len(sleeps), lm._UMOUNT_RETRY_COUNT - 1)
        self.assertEqual(sum(1 for c in self.ops.calls if c == ("umount_at", "Könyvtár")), lm._UMOUNT_RETRY_COUNT)
        entries = lm.read_mountinfo(self.mi)
        self.assertIsNotNone(lm.find_mount_at(entries, self.target))
        self.assertTrue(lm.is_our_ssh_hide_mount(lm.find_mount_at(entries, self.target + "/SSH")))

    def test_umount_busy_transient_succeeds(self) -> None:
        rc, err = self._run_mount()
        self.assertEqual(rc, lm.RC_OK, err)
        self.ops.fail_umount_times["Könyvtár"] = [OSError(errno.EBUSY, "busy"), None]
        sleeps: list[float] = []
        rc_u, err_u = self._run_umount(sleeps=sleeps)
        self.assertEqual(rc_u, lm.RC_OK, err_u)
        self.assertEqual(len(sleeps), 1)
        self.assertIsNone(lm.find_mount_at(lm.read_mountinfo(self.mi), self.target))

    def test_umount_busy_shared_legacy_sets_private_before_restore(self) -> None:
        os.makedirs(os.path.join(self.target, "SSH"), exist_ok=True)
        with open(self.mi, "a", encoding="utf-8") as f:
            f.write(f"50 1 {self.src_dev} {self.src_root} {self.target} rw,idmapped shared:1 - ext4 /dev/sda2 rw\n")
            f.write(
                f"51 50 0:99 / {self.target}/SSH ro,nosuid,nodev,noexec shared:2 - "
                f"tmpfs {lm.SSH_HIDE_SRC} ro,size=4k,mode=555\n"
            )
        self.ops.fail_umount["Könyvtár"] = OSError(errno.EBUSY, "busy")
        rc_u, err_u = self._run_umount(sleeps=[])
        self.assertEqual(rc_u, lm.RC_FAILED)
        self.assertIn("SSH-rejtés visszaállítva", err_u)
        self.assertIn("set_private", [c[0] for c in self.ops.calls])
        self.assertTrue(lm.is_our_ssh_hide_mount(lm.find_mount_at(lm.read_mountinfo(self.mi), self.target + "/SSH")))

    def test_cmd_probe_success_and_only_own_file_deleted(self) -> None:
        keep_file = os.path.join(self.lib, "gazda.txt")
        with open(keep_file, "wb") as f:
            f.write(b"KEEP")
        # Nincs csatolva -> RC_ABSENT
        rc_absent, _ = self._run_probe(lambda _fd, _name: (False, None, "nem szabad futnia"))
        self.assertEqual(rc_absent, lm.RC_ABSENT)

        rc_m, err_m = self._run_mount()
        self.assertEqual(rc_m, lm.RC_OK, err_m)

        created_names: list[str] = []

        def _ok_runner(_tfd: int, name: str):
            created_names.append(name)
            p = os.path.join(self.lib, name)
            with open(p, "wb") as f:
                f.write(b"ok")
            st = os.stat(p)
            return (True, (st.st_dev, st.st_ino), "")

        rc_p, err_p = self._run_probe(_ok_runner)
        self.assertEqual(rc_p, lm.RC_OK, err_p)
        self.assertEqual(len(created_names), 1)
        self.assertFalse(os.path.exists(os.path.join(self.lib, created_names[0])))
        self.assertTrue(os.path.exists(keep_file))

    def test_cmd_probe_failures_and_cleanup(self) -> None:
        rc_m, err_m = self._run_mount()
        self.assertEqual(rc_m, lm.RC_OK, err_m)

        # Hibás gazda (65534:65534) -> RC_FAILED, runner sem fut
        self.ops.active_mount_owner = (65534, 65534)
        called = False

        def _never(_tfd: int, _name: str):
            nonlocal called
            called = True
            return (True, None, "")

        rc_bad_owner, err_bad_owner = self._run_probe(_never)
        self.assertEqual(rc_bad_owner, lm.RC_FAILED)
        self.assertIn("65534:65534", err_bad_owner)
        self.assertFalse(called)

        # EOVERFLOW íráskor -> RC_FAILED, maradék fájl törölve
        self.ops.active_mount_owner = (1023, 1023)
        leftover: list[str] = []

        def _fail_after_create(_tfd: int, name: str):
            leftover.append(name)
            with open(os.path.join(self.lib, name), "wb") as f:
                f.write(b"x")
            return (False, None, "Value too large for defined data type")

        rc_eov, err_eov = self._run_probe(_fail_after_create)
        self.assertEqual(rc_eov, lm.RC_FAILED)
        self.assertIn("Value too large", err_eov)
        self.assertFalse(os.path.exists(os.path.join(self.lib, leftover[0])))

        # Rossz Linux oldali tulajdonos -> RC_FAILED, fájl törölve
        wrong_owner_name: list[str] = []

        def _wrong_owner(_tfd: int, name: str):
            wrong_owner_name.append(name)
            p = os.path.join(self.lib, name)
            with open(p, "wb") as f:
                f.write(b"x")
            st = os.stat(p)
            return (True, (st.st_dev, st.st_ino), "")

        real_stat = os.stat

        def _fake_stat(path, *args, **kwargs):
            st = real_stat(path, *args, **kwargs)
            if isinstance(path, str) and path.startswith(".pth-probe-"):
                return self._stat_with_owner(st, 65534, 65534)
            return st

        buf = io.StringIO()
        with (
            mock.patch("os.fstat", side_effect=self._fstat_with_virtual_mount),
            mock.patch("os.stat", side_effect=_fake_stat),
            redirect_stderr(buf),
        ):
            rc_wo = lm.cmd_probe(self.home, self.uid, self.gid, mountinfo_path=self.mi, probe_runner=_wrong_owner)
        self.assertEqual(rc_wo, lm.RC_FAILED)
        self.assertIn("65534:65534", buf.getvalue())
        self.assertFalse(os.path.exists(os.path.join(self.lib, wrong_owner_name[0])))

        # SSH propagáció Linux oldalra -> RC_FAILED
        with open(self.mi, "a", encoding="utf-8") as f:
            f.write(
                f"99 1 0:99 / {self.lib}/SSH ro,nosuid,nodev,noexec shared:1 - "
                f"tmpfs {lm.SSH_HIDE_SRC} ro,size=4k,mode=555\n"
            )
        rc_leak, err_leak = self._run_probe(_never)
        self.assertEqual(rc_leak, lm.RC_FAILED)
        self.assertIn("átterjedt", err_leak)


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

    def test_probe_wrapper_and_missing_helper(self) -> None:
        bash = _helpers.find_bash()
        root_sh = _helpers.posix(os.path.join(SRC, "pi5-touch-home-root"))
        with tempfile.TemporaryDirectory(prefix="pth-b01-prb-") as d:
            fake_helper = os.path.join(d, "library_mount.py")
            with open(fake_helper, "w", encoding="utf-8", newline="\n") as f:
                f.write("import os, sys\nprint('ARGS=' + ' '.join(sys.argv[1:]))\nsys.exit(int(os.environ['FAKE_RC']))\n")
            script = f"""
set -u
MOUNTINFO=/proc/self/mountinfo
LIB_MOUNT_HELPER='{_helpers.posix(fake_helper)}'
eval "$(sed -n '/^android_probe_library() {{/,/^}}/p' '{root_sh}')"
FAKE_RC=0 android_probe_library "$(id -un)" '{_helpers.posix(d)}'
"""
            r = subprocess.run([bash, "-c", script], capture_output=True, text=True, timeout=10)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("ARGS=probe --user ", r.stdout)
            script_miss = f"""
set -u
MOUNTINFO=/proc/self/mountinfo
LIB_MOUNT_HELPER='{_helpers.posix(os.path.join(d, 'missing.py'))}'
eval "$(sed -n '/^android_probe_library() {{/,/^}}/p' '{root_sh}')"
android_probe_library "$(id -un)" '{_helpers.posix(d)}'
"""
            r2 = subprocess.run([bash, "-c", script_miss], capture_output=True, text=True, timeout=10)
            self.assertEqual(r2.returncode, 2)


_REAL_KERNEL_CHILD = r"""
import ctypes, errno, os, shutil, stat, sys, tempfile
sys.path.insert(0, sys.argv[1])
import library_mount as lm

CLONE_NEWNS = 0x00020000
MS_REC = 16384
MS_PRIVATE = 1 << 18
libc = ctypes.CDLL("libc.so.6", use_errno=True)
libc.unshare.argtypes = [ctypes.c_int]
libc.unshare.restype = ctypes.c_int
libc.mount.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_ulong, ctypes.c_void_p]
libc.mount.restype = ctypes.c_int

if libc.unshare(CLONE_NEWNS) != 0:
    sys.stderr.write(f"SKIP:unshare(CLONE_NEWNS): {os.strerror(ctypes.get_errno())}\n")
    sys.exit(77)
if libc.mount(None, b"/", None, MS_REC | MS_PRIVATE, None) != 0:
    sys.stderr.write(f"SKIP:mount(MS_PRIVATE): {os.strerror(ctypes.get_errno())}\n")
    sys.exit(77)

base_parent = os.environ.get("PTH_REAL_MOUNT_TEST_DIR") or None
tmp = os.path.realpath(tempfile.mkdtemp(prefix="pth-b01-kern-", dir=base_parent))
os.chmod(tmp, 0o755)
home = os.path.join(tmp, "home", "u1")
lib = os.path.join(home, "Könyvtár")
media0 = os.path.join(home, ".local", "share", "waydroid", "data", "media", "0")
target = os.path.join(media0, "Könyvtár")
uid_u, gid_u = 1000, 1000

def make_dirs():
    cur = tmp
    for p in ("home", "u1"):
        cur = os.path.join(cur, p)
        os.mkdir(cur, 0o755)
        os.chown(cur, uid_u, gid_u)
    os.makedirs(media0, mode=0o755)
    for rel in (".local", ".local/share", ".local/share/waydroid", ".local/share/waydroid/data"):
        os.chown(os.path.join(home, rel), uid_u, gid_u)
    for rel in (".local/share/waydroid/data/media", ".local/share/waydroid/data/media/0"):
        os.chown(os.path.join(home, rel), 1023, 1023)
    os.mkdir(lib, 0o755)
    os.chown(lib, uid_u, gid_u)
    for sub in lm.LIBRARY_SUBDIRS:
        sd = os.path.join(lib, sub)
        os.mkdir(sd, 0o755)
        os.chown(sd, uid_u, gid_u)
    with open(os.path.join(lib, "SSH", "secret.pub"), "wb") as f:
        f.write(b"ssh-ed25519 TEST\n")
    os.chown(os.path.join(lib, "SSH", "secret.pub"), uid_u, gid_u)

def make_reversed_mount():
    ops = lm.MountOps()
    lib_fd = os.open(lib, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    os.makedirs(target, mode=0o770, exist_ok=True)
    os.chown(target, 1023, 1023)
    tgt_fd = os.open(target, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    ot_fd = ops.open_tree_clone(lib_fd)
    ops.set_private(ot_fd)
    # Régi fordított leképezés reprodukálása
    rr, rw = os.pipe()
    dr, dw = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(rr); os.close(dw)
        if libc.unshare(lm.CLONE_NEWUSER) != 0:
            os.write(rw, b"E"); os._exit(1)
        os.write(rw, b"1"); os.read(dr, 1); os._exit(0)
    os.close(rw); os.close(dr)
    try:
        assert os.read(rr, 1) == b"1"
        with open(f"/proc/{pid}/uid_map", "wb") as f:
            f.write(f"0 0 1\n1023 {uid_u} 1\n".encode("ascii"))
        with open(f"/proc/{pid}/gid_map", "wb") as f:
            f.write(f"0 0 1\n1023 {gid_u} 1\n".encode("ascii"))
        ufd = os.open(f"/proc/{pid}/ns/user", os.O_RDONLY | os.O_CLOEXEC)
    finally:
        os.write(dw, b"x"); os.close(dw); os.close(rr); os.waitpid(pid, 0)
    try:
        attr = lm._MountAttr(lm.MOUNT_ATTR_IDMAP, 0, 0, ufd)
        if libc.mount_setattr(ot_fd, b"", lm.AT_EMPTY_PATH, ctypes.byref(attr), ctypes.sizeof(attr)) != 0:
            err = ctypes.get_errno()
            sys.stderr.write(f"SKIP:mount_setattr(idmap): {os.strerror(err)}\n")
            sys.exit(77)
    finally:
        os.close(ufd)
    ssh_fd = os.open("SSH", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=ot_fd)
    t_fd = ops.create_ssh_hide_tmpfs()
    ops.move_mount_fd(t_fd, ssh_fd)
    os.close(t_fd); os.close(ssh_fd)
    ops.move_mount_fd(ot_fd, tgt_fd)
    os.close(ot_fd); os.close(tgt_fd); os.close(lib_fd)

try:
    make_dirs()
    # 1. Valódi csatolás + 1023:1023 írás-próba + SSH-rejtés
    rc = lm.cmd_mount(home, uid_u, gid_u)
    assert rc == lm.RC_OK, f"cmd_mount rc={rc}"
    st = os.stat(target)
    assert (st.st_uid, st.st_gid) == (1023, 1023), f"rossz gazda: {st.st_uid}:{st.st_gid}"
    assert os.listdir(os.path.join(target, "SSH")) == [], "SSH látszik a csatolásban!"
    assert os.path.exists(os.path.join(lib, "SSH", "secret.pub")), "Linux SSH eltűnt!"
    assert lm.cmd_probe(home, uid_u, gid_u) == lm.RC_OK, "cmd_probe sikertelen"
    assert not any(n.startswith(".pth-probe-") for n in os.listdir(lib)), "maradt próbafájl"
    # Képek almappába valódi írás 1023-ként -> Linuxon 1000:1000
    t_pics = os.open(os.path.join(target, "Képek"), os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    pid = os.fork()
    if pid == 0:
        try:
            os.setgroups([]); os.setgid(1023); os.setuid(1023)
            fd = os.open("kern-test.txt", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=t_pics)
            os.write(fd, b"hello"); os.close(fd)
            os._exit(0)
        except BaseException:
            os._exit(1)
    os.close(t_pics)
    _, status = os.waitpid(pid, 0)
    assert os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0, "1023 írás Képek-be sikertelen"
    p_linux = os.path.join(lib, "Képek", "kern-test.txt")
    pst = os.stat(p_linux)
    assert (pst.st_uid, pst.st_gid) == (uid_u, gid_u), f"Linux gazda: {pst.st_uid}:{pst.st_gid}"
    os.unlink(p_linux)

    # 2. Foglalt leválasztás -> SSH-rejtés azonnal visszakerül
    busy_fd = os.open(os.path.join(target, "Képek"), os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        rc_u_busy = lm.cmd_umount(home, uid_u, retry_sleep=lambda _s: None)
        assert rc_u_busy == lm.RC_FAILED, f"foglalt umount rc={rc_u_busy}"
        assert os.listdir(os.path.join(target, "SSH")) == [], "foglalt umount után látszik az SSH!"
        entries = lm.read_mountinfo()
        ssh_e = lm.find_mount_at(entries, target + "/SSH")
        assert ssh_e is not None and lm.is_our_ssh_hide_mount(ssh_e), "SSH tmpfs nem állt vissza!"
    finally:
        os.close(busy_fd)
    assert lm.cmd_umount(home, uid_u, retry_sleep=lambda _s: None) == lm.RC_OK

    # 3. Régi fordított csatolás -> 65534, cmd_probe bukik, cmd_mount lecseréli
    make_reversed_mount()
    rst = os.stat(target)
    assert (rst.st_uid, rst.st_gid) != (1023, 1023), f"váratlanul jó fordított csatolás: {rst.st_uid}:{rst.st_gid}"
    assert lm.cmd_probe(home, uid_u, gid_u) == lm.RC_FAILED, "cmd_probe átment fordított csatoláson!"
    assert lm.cmd_mount(home, uid_u, gid_u) == lm.RC_OK, "cmd_mount nem cserélte le a fordított csatolást!"
    rst2 = os.stat(target)
    assert (rst2.st_uid, rst2.st_gid) == (1023, 1023)
    assert lm.cmd_probe(home, uid_u, gid_u) == lm.RC_OK
    assert lm.cmd_umount(home, uid_u, retry_sleep=lambda _s: None) == lm.RC_OK
finally:
    try:
        lm.cmd_umount(home, uid_u, retry_sleep=lambda _s: None)
    except Exception:
        pass
    try:
        entries = lm.read_mountinfo()
        if lm.find_mount_at(entries, target) is None and lm.find_mount_at(entries, target + "/SSH") is None:
            shutil.rmtree(tmp, ignore_errors=True)
    except Exception:
        pass
"""


@unittest.skipUnless(
    sys.platform == "linux" and getattr(os, "geteuid", lambda: -1)() == 0,
    "valódi kernel mount-névtér próba csak Linuxon rootként fut",
)
class TestLibraryMountRealKernel(unittest.TestCase):
    def test_real_kernel_mount_probe_replace_and_busy_umount(self) -> None:
        r = subprocess.run(
            [sys.executable, "-c", _REAL_KERNEL_CHILD, SRC],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if r.returncode == 77:
            self.skipTest(r.stderr.strip() or "kernel nem támogatja az izolált mount-névteres idmap próbát")
        self.assertEqual(r.returncode, 0, f"stdout={r.stdout}\nstderr={r.stderr}")


if __name__ == "__main__":
    unittest.main()
