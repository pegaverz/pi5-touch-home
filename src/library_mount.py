#!/usr/bin/env python3
"""Biztonságos, fájlleíró-alapú Könyvtár csatolás és leválasztás Androidhoz (Waydroid).

Csak a root segédprogram (``pi5-touch-home-root``) hívja.

Megoldott védelmek (B-01):
- A felhasználó home mappájától komponensenként ``dir_fd`` + ``O_NOFOLLOW`` +
  ``O_DIRECTORY`` + ``O_CLOEXEC`` módon nyit meg minden mappát (nincs symlink-követés).
- A tulajdonost és a ``(st_dev, st_ino)`` párt ``fstat``-tal ellenőrzi; meglévő
  ``~/Könyvtár`` vagy almappa tulajdonosát és jogait soha nem módosítja.
- Csatolás az új Linux mount API-val (``open_tree`` → ``mount_setattr`` ``MS_PRIVATE``
  + ``MOUNT_ATTR_IDMAP`` → ``fsopen``/``fsconfig``/``fsmount`` ``tmpfs`` az ``SSH``
  almappára még a leválasztott fán → ``move_mount`` ``MOVE_MOUNT_F_EMPTY_PATH |
  MOVE_MOUNT_T_EMPTY_PATH``): nincs útvonal-feloldás, nincs ``/proc/self/fd/N``
  kanonizálási verseny, nincs szivárgó ``shared`` propagáció a Linux oldali
  ``~/Könyvtár/SSH``-ra, és egyetlen mikroszekundumig sem látszik az ``SSH`` mappa
  Androidból.
- A nem biztonságos útvonal-alapú ``bindfs`` tartalék ág és a sima ``mount --bind``
  visszaesés megszűnt: ha az ID-leképezett csatolás nem támogatott, biztonságos
  hibával (``rc=2``) áll meg.
- Leválasztás: ``/proc/self/mountinfo`` alapján igazolja, hogy a csatolás valóban
  a sajátunk (forrás + cél + ``fstype``), idegen csatolást soha nem választ le;
  a szülő leíróra ``fchdir`` + ``umount2(relatív_név, UMOUNT_NOFOLLOW)`` (nincs
  ``MNT_DETACH`` / ``umount -l``).
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import errno
import os
import re
import secrets
import stat
import sys
import time
from dataclasses import dataclass
from typing import Callable, Optional

LIBRARY_NAME = "Könyvtár"
LIBRARY_SUBDIRS = ("Képek", "Képernyőképek", "Dokumentumok", "Zene", "SSH")
MEDIA0_COMPONENTS = (".local", "share", "waydroid", "data", "media", "0")
SSH_HIDE_DIR = "SSH"
SSH_HIDE_SRC = "pi5-touch-home-ssh-hidden"
MEDIA_RW_UID = 1023
MEDIA_RW_GID = 1023
DEFAULT_MOUNTINFO = "/proc/self/mountinfo"
_UMOUNT_RETRY_COUNT = 3
_UMOUNT_RETRY_DELAYS = (0.05, 0.1)

# Kilépési kódok a pi5-touch-home-root felé
RC_OK = 0
RC_ERROR = 1
RC_FAILED = 2
RC_ABSENT = 10  # a media/0 még nem létezik (nem hiba, állapotfájl változatlan)
RC_PLAIN = 11  # régi sima bind csatolás nem váltható le (felület: plain)

# Linux mount / open konstansok (aarch64 és x86_64 azonosak)
AT_EMPTY_PATH = 0x1000
OPEN_TREE_CLONE = 1
OPEN_TREE_CLOEXEC = os.O_CLOEXEC
MOVE_MOUNT_F_EMPTY_PATH = 0x04
MOVE_MOUNT_T_EMPTY_PATH = 0x40
FSOPEN_CLOEXEC = 0x01
FSMOUNT_CLOEXEC = 0x01
FSCONFIG_SET_FLAG = 0
FSCONFIG_SET_STRING = 1
FSCONFIG_CMD_CREATE = 6
MOUNT_ATTR_RDONLY = 0x01
MOUNT_ATTR_NOSUID = 0x02
MOUNT_ATTR_NODEV = 0x04
MOUNT_ATTR_NOEXEC = 0x08
MOUNT_ATTR_IDMAP = 0x00100000
MS_PRIVATE = 1 << 18
UMOUNT_NOFOLLOW = 8
CLONE_NEWUSER = 0x10000000
STATX_MNT_ID = 0x00001000

_DIR_OPEN_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_MOUNTINFO_UNESCAPE_RE = re.compile(r"\\(040|011|012|134)")
_MOUNTINFO_UNESCAPE_MAP = {
    "040": " ",
    "011": "\t",
    "012": "\n",
    "134": "\\",
}
_USER_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")


class _MountAttr(ctypes.Structure):
    _fields_ = [
        ("attr_set", ctypes.c_uint64),
        ("attr_clr", ctypes.c_uint64),
        ("propagation", ctypes.c_uint64),
        ("userns_fd", ctypes.c_uint64),
    ]


class _StatxTimestamp(ctypes.Structure):
    _fields_ = [
        ("tv_sec", ctypes.c_int64),
        ("tv_nsec", ctypes.c_uint32),
        ("__reserved", ctypes.c_int32),
    ]


class _Statx(ctypes.Structure):
    _fields_ = [
        ("stx_mask", ctypes.c_uint32),
        ("stx_blksize", ctypes.c_uint32),
        ("stx_attributes", ctypes.c_uint64),
        ("stx_nlink", ctypes.c_uint32),
        ("stx_uid", ctypes.c_uint32),
        ("stx_gid", ctypes.c_uint32),
        ("stx_mode", ctypes.c_uint16),
        ("__spare0", ctypes.c_uint16 * 1),
        ("stx_ino", ctypes.c_uint64),
        ("stx_size", ctypes.c_uint64),
        ("stx_blocks", ctypes.c_uint64),
        ("stx_attributes_mask", ctypes.c_uint64),
        ("stx_atime", _StatxTimestamp),
        ("stx_btime", _StatxTimestamp),
        ("stx_ctime", _StatxTimestamp),
        ("stx_mtime", _StatxTimestamp),
        ("stx_rdev_major", ctypes.c_uint32),
        ("stx_rdev_minor", ctypes.c_uint32),
        ("stx_dev_major", ctypes.c_uint32),
        ("stx_dev_minor", ctypes.c_uint32),
        ("stx_mnt_id", ctypes.c_uint64),
        ("stx_dio_mem_align", ctypes.c_uint32),
        ("stx_dio_offset_align", ctypes.c_uint32),
        ("stx_subvol", ctypes.c_uint64),
        ("stx_atomic_write_unit_min", ctypes.c_uint32),
        ("stx_atomic_write_unit_max", ctypes.c_uint32),
        ("stx_atomic_write_segments_max", ctypes.c_uint32),
        ("stx_dio_read_offset_align", ctypes.c_uint32),
        ("stx_atomic_write_unit_max_opt", ctypes.c_uint32),
        ("__spare2", ctypes.c_uint32 * 1),
        ("__spare3", ctypes.c_uint64 * 8),
    ]


@dataclass(frozen=True)
class MountEntry:
    mount_id: int
    parent_id: int
    dev: str
    root: str
    mountpoint: str
    vfs_options: tuple[str, ...]
    optional_fields: tuple[str, ...]
    fstype: str
    source: str
    super_options: tuple[str, ...]

    @property
    def is_idmapped(self) -> bool:
        return "idmapped" in self.vfs_options

    @property
    def is_ro(self) -> bool:
        return "ro" in self.vfs_options

    @property
    def shared_group(self) -> Optional[str]:
        for tok in self.optional_fields:
            if tok.startswith("shared:"):
                return tok
        return None


def _unescape_mountinfo(field: str) -> str:
    return _MOUNTINFO_UNESCAPE_RE.sub(lambda m: _MOUNTINFO_UNESCAPE_MAP[m.group(1)], field)


def parse_mountinfo_text(text: str) -> list[MountEntry]:
    entries: list[MountEntry] = []
    for raw_line in text.splitlines():
        if not raw_line:
            continue
        parts = raw_line.split(" ")
        if len(parts) < 10:
            continue
        try:
            sep = parts.index("-", 6)
        except ValueError:
            continue
        if sep + 3 >= len(parts):
            continue
        try:
            mnt_id = int(parts[0])
            parent_id = int(parts[1])
        except ValueError:
            continue
        dev = parts[2]
        root = _unescape_mountinfo(parts[3])
        mountpoint = _unescape_mountinfo(parts[4])
        vfs_opts = tuple(p for p in parts[5].split(",") if p)
        opt_fields = tuple(parts[6:sep])
        fstype = _unescape_mountinfo(parts[sep + 1])
        source = _unescape_mountinfo(parts[sep + 2])
        super_opts = tuple(p for p in parts[sep + 3].split(",") if p)
        entries.append(
            MountEntry(
                mount_id=mnt_id,
                parent_id=parent_id,
                dev=dev,
                root=root,
                mountpoint=mountpoint,
                vfs_options=vfs_opts,
                optional_fields=opt_fields,
                fstype=fstype,
                source=source,
                super_options=super_opts,
            )
        )
    return entries


def read_mountinfo(path: str = DEFAULT_MOUNTINFO) -> list[MountEntry]:
    with open(path, "rb") as f:
        data = f.read().decode("utf-8", errors="surrogateescape")
    return parse_mountinfo_text(data)


def find_mount_at(entries: list[MountEntry], mountpoint: str) -> Optional[MountEntry]:
    """A legfelső csatolási bejegyzést adja vissza az adott kanonikus útvonalon."""
    found: Optional[MountEntry] = None
    for entry in entries:
        if entry.mountpoint == mountpoint:
            found = entry
    return found


def find_mount_by_id(entries: list[MountEntry], mount_id: int) -> Optional[MountEntry]:
    for entry in entries:
        if entry.mount_id == mount_id:
            return entry
    return None


def resolve_expected_source(
    entries: list[MountEntry], abs_path: str
) -> Optional[tuple[str, str, str, Optional[str]]]:
    """Meghatározza az ``abs_path`` mögötti (dev, root, fstype, shared_group) értéket a mountinfo-ból."""
    best: Optional[MountEntry] = None
    best_len = -1
    for entry in entries:
        mp = entry.mountpoint
        if mp == "/":
            match = abs_path.startswith("/")
        else:
            match = abs_path == mp or abs_path.startswith(mp + "/")
        if match and len(mp) >= best_len:
            best = entry
            best_len = len(mp)
    if best is None:
        return None
    if best.mountpoint == "/":
        rel = abs_path[1:]
    else:
        rel = abs_path[len(best.mountpoint) :].lstrip("/")
    if not rel:
        src_root = best.root
    elif best.root == "/":
        src_root = "/" + rel
    else:
        src_root = best.root.rstrip("/") + "/" + rel
    return (best.dev, src_root, best.fstype, best.shared_group)


def is_our_library_mount(
    entry: MountEntry,
    expected_dev: str,
    expected_root: str,
    expected_fstype: str,
) -> bool:
    return (
        entry.dev == expected_dev
        and entry.root == expected_root
        and entry.fstype == expected_fstype
        and not entry.fstype.startswith("fuse")
        and entry.source != SSH_HIDE_SRC
    )


def is_our_ssh_hide_mount(entry: MountEntry) -> bool:
    return entry.fstype == "tmpfs" and entry.source == SSH_HIDE_SRC and entry.is_ro


def _err_msg(msg: str) -> None:
    sys.stderr.write(msg + "\n")
    sys.stderr.flush()


class MountOps:
    """Rendszerhívás-burkoló (egységtesztben könnyen helyettesíthető)."""

    def __init__(self) -> None:
        self._libc = ctypes.CDLL("libc.so.6", use_errno=True)
        self._libc.open_tree.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        self._libc.open_tree.restype = ctypes.c_int
        self._libc.move_mount.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        self._libc.move_mount.restype = ctypes.c_int
        self._libc.mount_setattr.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
            ctypes.POINTER(_MountAttr),
            ctypes.c_size_t,
        ]
        self._libc.mount_setattr.restype = ctypes.c_int
        self._libc.fsopen.argtypes = [ctypes.c_char_p, ctypes.c_uint]
        self._libc.fsopen.restype = ctypes.c_int
        self._libc.fsconfig.argtypes = [
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_char_p,
            ctypes.c_void_p,
            ctypes.c_int,
        ]
        self._libc.fsconfig.restype = ctypes.c_int
        self._libc.fsmount.argtypes = [ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
        self._libc.fsmount.restype = ctypes.c_int
        self._libc.umount2.argtypes = [ctypes.c_char_p, ctypes.c_int]
        self._libc.umount2.restype = ctypes.c_int
        self._libc.unshare.argtypes = [ctypes.c_int]
        self._libc.unshare.restype = ctypes.c_int
        self._libc.statx.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.POINTER(_Statx),
        ]
        self._libc.statx.restype = ctypes.c_int

    @staticmethod
    def _oserr(err: int, what: str) -> OSError:
        return OSError(err, os.strerror(err), what)

    def get_mount_id(self, fd: int) -> Optional[int]:
        buf = _Statx()
        ctypes.set_errno(0)
        rc = self._libc.statx(fd, b"", AT_EMPTY_PATH, STATX_MNT_ID, ctypes.byref(buf))
        if rc != 0:
            return None
        if not (buf.stx_mask & STATX_MNT_ID):
            return None
        return int(buf.stx_mnt_id)

    def open_tree_clone(self, src_fd: int) -> int:
        ctypes.set_errno(0)
        fd = self._libc.open_tree(src_fd, b"", OPEN_TREE_CLONE | OPEN_TREE_CLOEXEC | AT_EMPTY_PATH)
        if fd < 0:
            raise self._oserr(ctypes.get_errno(), "open_tree")
        return int(fd)

    def set_private(self, tree_fd: int) -> None:
        attr = _MountAttr(0, 0, MS_PRIVATE, 0)
        ctypes.set_errno(0)
        if self._libc.mount_setattr(tree_fd, b"", AT_EMPTY_PATH, ctypes.byref(attr), ctypes.sizeof(attr)) != 0:
            raise self._oserr(ctypes.get_errno(), "mount_setattr(MS_PRIVATE)")

    def _create_idmap_userns_fd(self, uid_u: int, gid_u: int) -> int:
        ready_r, ready_w = os.pipe()
        done_r, done_w = os.pipe()
        pid = os.fork()
        if pid == 0:
            try:
                os.close(ready_r)
                os.close(done_w)
                ctypes.set_errno(0)
                if self._libc.unshare(CLONE_NEWUSER) != 0:
                    os.write(ready_w, b"E")
                    os._exit(1)
                os.write(ready_w, b"1")
                os.read(done_r, 1)
                os._exit(0)
            except BaseException:
                os._exit(1)
        os.close(ready_w)
        os.close(done_r)
        userns_fd = -1
        try:
            sig = os.read(ready_r, 1)
            if sig != b"1":
                raise OSError(errno.EPERM, "unshare(CLONE_NEWUSER) sikertelen")
            # Csatolási idmap sorrend: <lemezen_lévő_id> <csatoláson_látható_id> 1
            # (ext4 1000 <-> Android media_rw 1023)
            uid_map = f"0 0 1\n{uid_u} {MEDIA_RW_UID} 1\n".encode("ascii")
            gid_map = f"0 0 1\n{gid_u} {MEDIA_RW_GID} 1\n".encode("ascii")
            with open(f"/proc/{pid}/uid_map", "wb") as f:
                f.write(uid_map)
            with open(f"/proc/{pid}/gid_map", "wb") as f:
                f.write(gid_map)
            userns_fd = os.open(f"/proc/{pid}/ns/user", os.O_RDONLY | os.O_CLOEXEC)
            return userns_fd
        except BaseException:
            if userns_fd >= 0:
                os.close(userns_fd)
            raise
        finally:
            with contextlib.suppress(OSError):
                os.write(done_w, b"x")
            os.close(done_w)
            os.close(ready_r)
            with contextlib.suppress(ChildProcessError):
                os.waitpid(pid, 0)

    def set_idmap(self, tree_fd: int, uid_u: int, gid_u: int) -> None:
        if uid_u <= 0 or gid_u <= 0:
            raise OSError(errno.EINVAL, "nem érvényes felhasználói azonosító az idmap-hez")
        if uid_u == MEDIA_RW_UID and gid_u == MEDIA_RW_GID:
            return
        userns_fd = self._create_idmap_userns_fd(uid_u, gid_u)
        try:
            attr = _MountAttr(MOUNT_ATTR_IDMAP, 0, 0, userns_fd)
            ctypes.set_errno(0)
            if self._libc.mount_setattr(tree_fd, b"", AT_EMPTY_PATH, ctypes.byref(attr), ctypes.sizeof(attr)) != 0:
                raise self._oserr(ctypes.get_errno(), "mount_setattr(MOUNT_ATTR_IDMAP)")
        finally:
            os.close(userns_fd)

    def create_ssh_hide_tmpfs(self) -> int:
        ctypes.set_errno(0)
        fsfd = self._libc.fsopen(b"tmpfs", FSOPEN_CLOEXEC)
        if fsfd < 0:
            raise self._oserr(ctypes.get_errno(), "fsopen(tmpfs)")
        try:
            for key, val in (
                (b"source", SSH_HIDE_SRC.encode("ascii")),
                (b"size", b"4k"),
                (b"mode", b"0555"),
            ):
                ctypes.set_errno(0)
                if self._libc.fsconfig(fsfd, FSCONFIG_SET_STRING, key, val, 0) != 0:
                    raise self._oserr(ctypes.get_errno(), f"fsconfig({key.decode()})")
            ctypes.set_errno(0)
            if self._libc.fsconfig(fsfd, FSCONFIG_SET_FLAG, b"ro", None, 0) != 0:
                raise self._oserr(ctypes.get_errno(), "fsconfig(ro)")
            ctypes.set_errno(0)
            if self._libc.fsconfig(fsfd, FSCONFIG_CMD_CREATE, None, None, 0) != 0:
                raise self._oserr(ctypes.get_errno(), "fsconfig(create)")
            attr_flags = MOUNT_ATTR_RDONLY | MOUNT_ATTR_NOSUID | MOUNT_ATTR_NODEV | MOUNT_ATTR_NOEXEC
            ctypes.set_errno(0)
            mfd = self._libc.fsmount(fsfd, FSMOUNT_CLOEXEC, attr_flags)
            if mfd < 0:
                raise self._oserr(ctypes.get_errno(), "fsmount(tmpfs)")
            return int(mfd)
        finally:
            os.close(fsfd)

    def move_mount_fd(self, from_fd: int, to_fd: int) -> None:
        ctypes.set_errno(0)
        if self._libc.move_mount(from_fd, b"", to_fd, b"", MOVE_MOUNT_F_EMPTY_PATH | MOVE_MOUNT_T_EMPTY_PATH) != 0:
            raise self._oserr(ctypes.get_errno(), "move_mount")

    def umount_at(self, parent_fd: int, name: str) -> None:
        prev = os.open(".", _DIR_OPEN_FLAGS)
        try:
            os.fchdir(parent_fd)
            ctypes.set_errno(0)
            if self._libc.umount2(os.fsencode(name), UMOUNT_NOFOLLOW) != 0:
                raise self._oserr(ctypes.get_errno(), f"umount2({name})")
        finally:
            try:
                os.fchdir(prev)
            finally:
                os.close(prev)


def _validate_home_arg(home: str) -> Optional[str]:
    if not home or "\x00" in home or "\n" in home or "\r" in home:
        return None
    if not os.path.isabs(home):
        return None
    parts = [p for p in home.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return None
    return "/" + "/".join(parts)


def _open_abs_dir_nofollow(abs_path: str) -> int:
    """Kanonikus abszolút könyvtár megnyitása ``/``-tól komponensenként, ``O_NOFOLLOW``-val."""
    cur_fd = os.open("/", _DIR_OPEN_FLAGS)
    try:
        for part in abs_path.split("/"):
            if not part:
                continue
            if part in (".", ".."):
                raise OSError(errno.EINVAL, "tiltott útvonal-komponens", part)
            nxt_fd = os.open(part, _DIR_OPEN_FLAGS, dir_fd=cur_fd)
            os.close(cur_fd)
            cur_fd = nxt_fd
        return cur_fd
    except BaseException:
        os.close(cur_fd)
        raise


def _walk_open_nofollow(
    base_fd: int,
    components: tuple[str, ...],
    owner_check: Callable[[int, os.stat_result], bool],
) -> tuple[Optional[int], bool]:
    """Végigsétál a komponenseken ``dir_fd + O_NOFOLLOW + O_DIRECTORY`` módon.

    Visszaadja: ``(fd, unsafe)``.
    - ``(fd, False)``: minden létező komponens biztonságos és a tulajdonos megfelelő.
    - ``(None, False)``: valamelyik komponens nem létezik.
    - ``(None, True)``: symlink, nem könyvtár, vagy nem megbízható tulajdonos.
    """
    cur_fd = os.dup(base_fd)
    try:
        for idx, part in enumerate(components):
            if not part or "/" in part or part in (".", ".."):
                os.close(cur_fd)
                return (None, True)
            try:
                nxt_fd = os.open(part, _DIR_OPEN_FLAGS, dir_fd=cur_fd)
            except FileNotFoundError:
                os.close(cur_fd)
                return (None, False)
            except OSError:
                os.close(cur_fd)
                return (None, True)
            os.close(cur_fd)
            cur_fd = nxt_fd
            st = os.fstat(cur_fd)
            if not stat.S_ISDIR(st.st_mode) or not owner_check(idx, st):
                os.close(cur_fd)
                return (None, True)
        return (cur_fd, False)
    except BaseException:
        os.close(cur_fd)
        raise


def _ensure_dir_nofollow(
    parent_fd: int,
    name: str,
    create_mode: int,
    create_uid: int,
    create_gid: int,
    allowed_uids: tuple[int, ...],
) -> int:
    """Megnyitja ``name``-t ``parent_fd`` alatt ``O_NOFOLLOW``-val; csak új létrehozáskor chown/chmod."""
    created = False
    try:
        os.mkdir(name, create_mode, dir_fd=parent_fd)
        created = True
    except FileExistsError:
        created = False
    fd = os.open(name, _DIR_OPEN_FLAGS, dir_fd=parent_fd)
    try:
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode):
            raise OSError(errno.ENOTDIR, "nem könyvtár", name)
        if created:
            if os.geteuid() == 0:
                os.fchown(fd, create_uid, create_gid)
            os.fchmod(fd, create_mode)
        elif st.st_uid not in allowed_uids:
            raise OSError(errno.EPERM, "nem várt tulajdonos", name)
        return fd
    except BaseException:
        os.close(fd)
        raise


def _umount_with_retry(
    ops: MountOps,
    parent_fd: int,
    name: str,
    *,
    retry_sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Korlátozott, rövid újrapróbálás EBUSY esetén (MNT_DETACH nélkül)."""
    last_err: Optional[OSError] = None
    for attempt in range(_UMOUNT_RETRY_COUNT):
        try:
            ops.umount_at(parent_fd, name)
            return
        except OSError as e:
            last_err = e
            if e.errno != errno.EBUSY or attempt + 1 >= _UMOUNT_RETRY_COUNT:
                raise
            delay_idx = min(attempt, len(_UMOUNT_RETRY_DELAYS) - 1)
            retry_sleep(_UMOUNT_RETRY_DELAYS[delay_idx])
    if last_err is not None:
        raise last_err


def _restore_ssh_hide(
    ops: MountOps,
    media0_fd: int,
    rel_name: str,
    expected_lib: str,
    expected_target: str,
    expected_dev: str,
    expected_root: str,
    expected_fstype: str,
    mountinfo_path: str,
    *,
    expected_src_shared: Optional[str] = None,
    expected_lib_id: Optional[tuple[int, int]] = None,
    expected_ssh_id: Optional[tuple[int, int]] = None,
) -> bool:
    """Elakadt leválasztás után azonnal visszaállítja az SSH-rejtő csak olvasható tmpfs-t."""
    try:
        entries = read_mountinfo(mountinfo_path)
    except OSError:
        return False
    tgt_entry = find_mount_at(entries, expected_target)
    if tgt_entry is None or not is_our_library_mount(tgt_entry, expected_dev, expected_root, expected_fstype):
        return False
    ssh_target = expected_target + "/" + SSH_HIDE_DIR
    cur_ssh = find_mount_at(entries, ssh_target)
    if cur_ssh is not None:
        return is_our_ssh_hide_mount(cur_ssh)

    tfd = -1
    sfd = -1
    tmpfs_fd = -1
    try:
        tfd = os.open(rel_name, _DIR_OPEN_FLAGS, dir_fd=media0_fd)
        if expected_lib_id is not None:
            tst = os.fstat(tfd)
            if (tst.st_dev, tst.st_ino) != expected_lib_id:
                return False
        if expected_src_shared is not None and tgt_entry.shared_group == expected_src_shared:
            # Propagáció megakadályozása a Linux oldali ~/Könyvtár/SSH felé
            ops.set_private(tfd)
        sfd = os.open(SSH_HIDE_DIR, _DIR_OPEN_FLAGS, dir_fd=tfd)
        if expected_ssh_id is not None:
            sst = os.fstat(sfd)
            if (sst.st_dev, sst.st_ino) != expected_ssh_id:
                return False
        tmpfs_fd = ops.create_ssh_hide_tmpfs()
        ops.move_mount_fd(tmpfs_fd, sfd)
    except OSError:
        return False
    finally:
        for fd in (tmpfs_fd, sfd, tfd):
            if fd >= 0:
                with contextlib.suppress(OSError):
                    os.close(fd)

    try:
        post_entries = read_mountinfo(mountinfo_path)
    except OSError:
        return False
    post_ssh = find_mount_at(post_entries, ssh_target)
    post_linux_ssh = find_mount_at(post_entries, expected_lib + "/" + SSH_HIDE_DIR)
    if post_linux_ssh is not None and is_our_ssh_hide_mount(post_linux_ssh):
        return False
    return post_ssh is not None and is_our_ssh_hide_mount(post_ssh)


def _umount_verified_pair(
    ops: MountOps,
    media0_fd: int,
    expected_target: str,
    expected_dev: str,
    expected_root: str,
    expected_fstype: str,
    mountinfo_path: str,
    *,
    expected_lib: Optional[str] = None,
    expected_src_shared: Optional[str] = None,
    expected_lib_id: Optional[tuple[int, int]] = None,
    expected_ssh_id: Optional[tuple[int, int]] = None,
    retry_sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Ellenőrzi a mountinfo-ban, hogy a cél és SSH a miénk, majd biztonságosan leválaszt.

    Ha a Könyvtár leválasztása az SSH-rejtés levétele után elakad (pl. EBUSY),
    azonnal visszaállítja az SSH-rejtést és hibával tér vissza.
    """
    entries = read_mountinfo(mountinfo_path)
    tgt_entry = find_mount_at(entries, expected_target)
    ssh_target = expected_target + "/" + SSH_HIDE_DIR
    ssh_entry = find_mount_at(entries, ssh_target)
    lib_path = expected_lib or expected_root
    src_shared = expected_src_shared
    if src_shared is None and expected_lib is not None:
        src_info = resolve_expected_source(entries, expected_lib)
        if src_info is not None:
            src_shared = src_info[3]

    if tgt_entry is None:
        if ssh_entry is None:
            return RC_OK
        if not is_our_ssh_hide_mount(ssh_entry):
            _err_msg("a Könyvtár/SSH idegen csatolás – nincs leválasztás")
            return RC_FAILED
        try:
            tfd = os.open(LIBRARY_NAME, _DIR_OPEN_FLAGS, dir_fd=media0_fd)
        except OSError:
            _err_msg("a csatolási pont útvonala nem biztonságos (symlink) – nincs leválasztás")
            return RC_FAILED
        try:
            _umount_with_retry(ops, tfd, SSH_HIDE_DIR, retry_sleep=retry_sleep)
        except OSError as e:
            _err_msg(f"a Könyvtár/SSH leválasztása sikertelen ({os.strerror(e.errno or 0)})")
            return RC_FAILED
        finally:
            os.close(tfd)
        return RC_OK

    if not is_our_library_mount(tgt_entry, expected_dev, expected_root, expected_fstype):
        _err_msg("a csatolási pont idegen csatolás – nincs leválasztás")
        return RC_FAILED

    removed_ssh = False
    observed_lib_id = expected_lib_id
    if ssh_entry is not None:
        if not is_our_ssh_hide_mount(ssh_entry):
            _err_msg("a Könyvtár/SSH idegen csatolás – nincs leválasztás")
            return RC_FAILED
        try:
            tfd = os.open(LIBRARY_NAME, _DIR_OPEN_FLAGS, dir_fd=media0_fd)
        except OSError:
            _err_msg("a csatolási pont útvonala nem biztonságos (symlink) – nincs leválasztás")
            return RC_FAILED
        try:
            if observed_lib_id is None:
                tst = os.fstat(tfd)
                observed_lib_id = (tst.st_dev, tst.st_ino)
            _umount_with_retry(ops, tfd, SSH_HIDE_DIR, retry_sleep=retry_sleep)
            removed_ssh = True
        except OSError as e:
            _err_msg(f"a Könyvtár/SSH leválasztása sikertelen ({os.strerror(e.errno or 0)})")
            return RC_FAILED
        finally:
            os.close(tfd)

    try:
        _umount_with_retry(ops, media0_fd, LIBRARY_NAME, retry_sleep=retry_sleep)
    except OSError as e:
        err_txt = os.strerror(e.errno or 0)
        if removed_ssh:
            restored = _restore_ssh_hide(
                ops,
                media0_fd,
                LIBRARY_NAME,
                lib_path,
                expected_target,
                expected_dev,
                expected_root,
                expected_fstype,
                mountinfo_path,
                expected_src_shared=src_shared,
                expected_lib_id=observed_lib_id,
                expected_ssh_id=expected_ssh_id,
            )
            if restored:
                _err_msg(f"a Könyvtár leválasztása sikertelen ({err_txt}) – az SSH-rejtés visszaállítva")
            else:
                _err_msg(
                    f"a Könyvtár leválasztása sikertelen ({err_txt}) – "
                    "FIGYELEM: az SSH-rejtés visszaállítása sem sikerült"
                )
        else:
            _err_msg(f"a Könyvtár leválasztása sikertelen ({err_txt})")
        return RC_FAILED
    return RC_OK


def _cleanup_mounted_by_id(
    ops: MountOps,
    media0_fd: int,
    lib_mount_id: Optional[int],
    expected_dev: str,
    expected_root: str,
    expected_fstype: str,
    expected_target: str,
    mountinfo_path: str,
    *,
    expected_lib: Optional[str] = None,
    expected_src_shared: Optional[str] = None,
    expected_lib_id: Optional[tuple[int, int]] = None,
    expected_ssh_id: Optional[tuple[int, int]] = None,
) -> None:
    """Versenyhelyzet/ellenőrzési hiba után csak a saját, ellenőrzött csatolás leválasztása."""
    entries = read_mountinfo(mountinfo_path)
    tgt_entry = find_mount_by_id(entries, lib_mount_id) if lib_mount_id is not None else None
    if tgt_entry is None:
        tgt_entry = find_mount_at(entries, expected_target)
    if tgt_entry is None or not is_our_library_mount(tgt_entry, expected_dev, expected_root, expected_fstype):
        return
    media0_prefix = expected_target.rsplit("/", 1)[0] + "/"
    if not tgt_entry.mountpoint.startswith(media0_prefix):
        return
    rel_name = tgt_entry.mountpoint[len(media0_prefix) :]
    if not rel_name or "/" in rel_name or rel_name in (".", ".."):
        return
    removed_ssh = False
    ssh_entry = find_mount_at(entries, tgt_entry.mountpoint + "/" + SSH_HIDE_DIR)
    if ssh_entry is not None and is_our_ssh_hide_mount(ssh_entry):
        try:
            tfd = os.open(rel_name, _DIR_OPEN_FLAGS, dir_fd=media0_fd)
        except OSError:
            tfd = -1
        if tfd >= 0:
            try:
                _umount_with_retry(ops, tfd, SSH_HIDE_DIR)
                removed_ssh = True
            except OSError:
                return
            finally:
                os.close(tfd)
    try:
        _umount_with_retry(ops, media0_fd, rel_name)
    except OSError:
        if removed_ssh:
            _restore_ssh_hide(
                ops,
                media0_fd,
                rel_name,
                expected_lib or expected_root,
                tgt_entry.mountpoint,
                expected_dev,
                expected_root,
                expected_fstype,
                mountinfo_path,
                expected_src_shared=expected_src_shared,
                expected_lib_id=expected_lib_id,
                expected_ssh_id=expected_ssh_id,
            )


def _media0_owner_ok(uid_u: int) -> Callable[[int, os.stat_result], bool]:
    # 0..3: .local, share, waydroid, data -> uid_u vagy root
    # 4..5: media, 0 -> 1023 (media_rw), uid_u vagy root
    def _check(idx: int, st: os.stat_result) -> bool:
        if idx < 4:
            return st.st_uid in (uid_u, 0)
        return st.st_uid in (MEDIA_RW_UID, uid_u, 0)

    return _check


def cmd_mount(
    home: str,
    uid_u: int,
    gid_u: int,
    *,
    mountinfo_path: str = DEFAULT_MOUNTINFO,
    ops: Optional[MountOps] = None,
    retry_sleep: Callable[[float], None] = time.sleep,
) -> int:
    ops = ops or MountOps()
    canon_home = _validate_home_arg(home)
    if canon_home is None:
        _err_msg("a felhasználó home útvonala nem biztonságos – nincs csatolás")
        return RC_FAILED

    try:
        home_fd = _open_abs_dir_nofollow(canon_home)
    except OSError:
        _err_msg("a felhasználó home útvonala nem biztonságos (symlink) – nincs csatolás")
        return RC_FAILED

    lib_fd = -1
    ssh_src_fd = -1
    media0_fd = -1
    target_fd = -1
    ot_fd = -1
    ot_ssh_fd = -1
    tmpfs_fd = -1
    try:
        home_st = os.fstat(home_fd)
        if not stat.S_ISDIR(home_st.st_mode) or home_st.st_uid not in (uid_u, 0):
            _err_msg("a felhasználó home mappájának tulajdonosa nem várt – nincs csatolás")
            return RC_FAILED

        # 1. ~/Könyvtár és almappák biztonságos megnyitása/létrehozása (meglévőt soha nem chown/chmod)
        try:
            lib_fd = _ensure_dir_nofollow(home_fd, LIBRARY_NAME, 0o755, uid_u, gid_u, (uid_u,))
        except OSError:
            _err_msg("a Könyvtár útvonala nem biztonságos (symlink) – nincs csatolás")
            return RC_FAILED
        lib_st = os.fstat(lib_fd)
        lib_id = (lib_st.st_dev, lib_st.st_ino)
        expected_lib = canon_home + "/" + LIBRARY_NAME

        for sub in LIBRARY_SUBDIRS:
            try:
                sfd = _ensure_dir_nofollow(lib_fd, sub, 0o755, uid_u, gid_u, (uid_u,))
            except OSError:
                if sub == SSH_HIDE_DIR:
                    _err_msg("a Könyvtár/SSH symlink – nincs csatolás")
                else:
                    _err_msg("a Könyvtár almappája nem biztonságos (symlink) – nincs csatolás")
                return RC_FAILED
            if sub == SSH_HIDE_DIR:
                ssh_src_fd = sfd
            else:
                os.close(sfd)
        ssh_src_st = os.fstat(ssh_src_fd)
        ssh_src_id = (ssh_src_st.st_dev, ssh_src_st.st_ino)

        # 2. ~/.local/share/waydroid/data/media/0 biztonságos megnyitása
        media0_fd_opt, unsafe = _walk_open_nofollow(home_fd, MEDIA0_COMPONENTS, _media0_owner_ok(uid_u))
        if unsafe:
            _err_msg("a Waydroid adatkönyvtár útvonala nem biztonságos (symlink) – nincs csatolás")
            return RC_FAILED
        if media0_fd_opt is None:
            return RC_ABSENT
        media0_fd = media0_fd_opt

        expected_target = canon_home + "/" + "/".join(MEDIA0_COMPONENTS) + "/" + LIBRARY_NAME
        expected_ssh_target = expected_target + "/" + SSH_HIDE_DIR

        entries = read_mountinfo(mountinfo_path)
        src_info = resolve_expected_source(entries, expected_lib)
        if src_info is None:
            _err_msg("a Könyvtár forrás csatolási pontja nem található – nincs csatolás")
            return RC_FAILED
        expected_dev, expected_root, expected_fstype, src_shared_group = src_info

        # 3. Ha már csatolva van a célon: csak a saját idmapped + biztonságos SSH-rejtés fogadható el
        existing = find_mount_at(entries, expected_target)
        if existing is not None:
            if not is_our_library_mount(existing, expected_dev, expected_root, expected_fstype):
                _err_msg("a csatolási pont idegen csatolás – nincs csatolás")
                return RC_FAILED
            if not existing.is_idmapped:
                rc_um = _umount_verified_pair(
                    ops,
                    media0_fd,
                    expected_target,
                    expected_dev,
                    expected_root,
                    expected_fstype,
                    mountinfo_path,
                    expected_lib=expected_lib,
                    expected_src_shared=src_shared_group,
                    expected_lib_id=lib_id,
                    expected_ssh_id=ssh_src_id,
                    retry_sleep=retry_sleep,
                )
                if rc_um != RC_OK:
                    _err_msg("a Könyvtár sima (UID-leképezés nélküli) csatolással fut, Androidból csak olvasható")
                    return RC_PLAIN
            elif src_shared_group is not None and existing.shared_group == src_shared_group:
                # Régi, nem MS_PRIVATE-re állított bind csatolás: lecseréljük, különben a tmpfs
                # propagálna a Linux oldali ~/Könyvtár/SSH-ra.
                rc_um = _umount_verified_pair(
                    ops,
                    media0_fd,
                    expected_target,
                    expected_dev,
                    expected_root,
                    expected_fstype,
                    mountinfo_path,
                    expected_lib=expected_lib,
                    expected_src_shared=src_shared_group,
                    expected_lib_id=lib_id,
                    expected_ssh_id=ssh_src_id,
                    retry_sleep=retry_sleep,
                )
                if rc_um != RC_OK:
                    _err_msg("a Könyvtár/SSH nem rejthető el Androidból – a Könyvtár nincs csatolva")
                    return RC_FAILED
            else:
                ssh_entry = find_mount_at(entries, expected_ssh_target)
                if ssh_entry is not None and not is_our_ssh_hide_mount(ssh_entry):
                    _err_msg("a Könyvtár/SSH Android oldalon idegen csatolás – nincs csatolás")
                    return RC_FAILED
                try:
                    tfd_cur = os.open(LIBRARY_NAME, _DIR_OPEN_FLAGS, dir_fd=media0_fd)
                except OSError:
                    _err_msg("a csatolási pont symlink – nincs csatolás")
                    return RC_FAILED
                replace_reversed = False
                bad_owner = (0, 0)
                try:
                    t_st = os.fstat(tfd_cur)
                    if (t_st.st_dev, t_st.st_ino) != lib_id:
                        _err_msg("a Könyvtár csatolása nem a várt helyre került – leválasztva")
                        return RC_FAILED
                    if t_st.st_uid != MEDIA_RW_UID or t_st.st_gid != MEDIA_RW_GID:
                        replace_reversed = True
                        bad_owner = (t_st.st_uid, t_st.st_gid)
                    else:
                        if ssh_entry is not None:
                            # Ellenőrizzük, hogy a Linux oldali ~/Könyvtár/SSH érintetlen-e
                            linux_ssh = find_mount_at(entries, expected_lib + "/" + SSH_HIDE_DIR)
                            if linux_ssh is not None and is_our_ssh_hide_mount(linux_ssh):
                                _err_msg("a Könyvtár/SSH nem rejthető el Androidból – a Könyvtár nincs csatolva")
                                return RC_FAILED
                            return RC_OK
                        # Meglévő, helyesen leképezett privát idmapped csatolás: SSH rejtése dir_fd-hez kötve
                        s_fd = os.open(SSH_HIDE_DIR, _DIR_OPEN_FLAGS, dir_fd=tfd_cur)
                        try:
                            s_st = os.fstat(s_fd)
                            if (s_st.st_dev, s_st.st_ino) != ssh_src_id:
                                _err_msg("a Könyvtár/SSH symlink – nincs csatolás")
                                return RC_FAILED
                            tmpfs_fd = ops.create_ssh_hide_tmpfs()
                            ops.move_mount_fd(tmpfs_fd, s_fd)
                        finally:
                            if tmpfs_fd >= 0:
                                os.close(tmpfs_fd)
                                tmpfs_fd = -1
                            os.close(s_fd)
                except OSError:
                    os.close(tfd_cur)
                    tfd_cur = -1
                    _umount_verified_pair(
                        ops,
                        media0_fd,
                        expected_target,
                        expected_dev,
                        expected_root,
                        expected_fstype,
                        mountinfo_path,
                        expected_lib=expected_lib,
                        expected_src_shared=src_shared_group,
                        expected_lib_id=lib_id,
                        expected_ssh_id=ssh_src_id,
                        retry_sleep=retry_sleep,
                    )
                    _err_msg("a Könyvtár/SSH nem rejthető el Androidból – a Könyvtár nincs csatolva")
                    return RC_FAILED
                finally:
                    if tfd_cur >= 0:
                        os.close(tfd_cur)
                if replace_reversed:
                    # Fordított vagy hibás ID-leképezésű régi csatolás: lecseréljük
                    rc_um = _umount_verified_pair(
                        ops,
                        media0_fd,
                        expected_target,
                        expected_dev,
                        expected_root,
                        expected_fstype,
                        mountinfo_path,
                        expected_lib=expected_lib,
                        expected_src_shared=src_shared_group,
                        expected_lib_id=lib_id,
                        expected_ssh_id=ssh_src_id,
                        retry_sleep=retry_sleep,
                    )
                    if rc_um != RC_OK:
                        _err_msg(
                            f"a Könyvtár régi (hibás ID-leképezésű: {bad_owner[0]}:{bad_owner[1]}) "
                            "csatolása foglalt – előbb állítsd le az Androidot"
                        )
                        return RC_FAILED
                else:
                    post_entries = read_mountinfo(mountinfo_path)
                    post_ssh = find_mount_at(post_entries, expected_ssh_target)
                    post_linux_ssh = find_mount_at(post_entries, expected_lib + "/" + SSH_HIDE_DIR)
                    if (
                        post_ssh is None
                        or not is_our_ssh_hide_mount(post_ssh)
                        or (post_linux_ssh is not None and is_our_ssh_hide_mount(post_linux_ssh))
                    ):
                        _umount_verified_pair(
                            ops,
                            media0_fd,
                            expected_target,
                            expected_dev,
                            expected_root,
                            expected_fstype,
                            mountinfo_path,
                            expected_lib=expected_lib,
                            expected_src_shared=src_shared_group,
                            expected_lib_id=lib_id,
                            expected_ssh_id=ssh_src_id,
                            retry_sleep=retry_sleep,
                        )
                        _err_msg("a Könyvtár/SSH nem rejthető el Androidból – a Könyvtár nincs csatolva")
                        return RC_FAILED
                    return RC_OK

        # 4. Célmappa biztosítása media0_fd alatt (O_NOFOLLOW + fstat)
        try:
            target_fd = _ensure_dir_nofollow(
                media0_fd, LIBRARY_NAME, 0o770, MEDIA_RW_UID, MEDIA_RW_GID, (MEDIA_RW_UID, uid_u, 0)
            )
        except OSError as e:
            if e.errno in (errno.ELOOP, errno.ENOTDIR):
                _err_msg("a csatolási pont symlink – nincs csatolás")
            else:
                _err_msg("a csatolási pont előkészítése nem sikerült")
            return RC_FAILED

        # 5. Leválasztott, MS_PRIVATE, ID-leképezett klónfa létrehozása (nincs útvonal-feloldás)
        try:
            ot_fd = ops.open_tree_clone(lib_fd)
            ops.set_private(ot_fd)
            ops.set_idmap(ot_fd, uid_u, gid_u)
        except OSError:
            _err_msg(
                "a Könyvtár csatolása nem sikerült (a kernel/fájlrendszer nem támogatja a biztonságos "
                "ID-leképezett csatolást; a nem biztonságos bindfs tartalék ág tiltva)"
            )
            return RC_FAILED

        # 6. SSH almappa elrejtése MÁR a leválasztott fán (nulla időablak, nulla propagáció a Linux oldalra)
        try:
            ot_ssh_fd = os.open(SSH_HIDE_DIR, _DIR_OPEN_FLAGS, dir_fd=ot_fd)
            ot_ssh_st = os.fstat(ot_ssh_fd)
            if (ot_ssh_st.st_dev, ot_ssh_st.st_ino) != ssh_src_id:
                _err_msg("a Könyvtár/SSH symlink – nincs csatolás")
                return RC_FAILED
            tmpfs_fd = ops.create_ssh_hide_tmpfs()
            ops.move_mount_fd(tmpfs_fd, ot_ssh_fd)
        except OSError:
            _err_msg("a Könyvtár/SSH nem rejthető el Androidból – a Könyvtár nincs csatolva")
            return RC_FAILED
        finally:
            if tmpfs_fd >= 0:
                os.close(tmpfs_fd)
                tmpfs_fd = -1
            if ot_ssh_fd >= 0:
                os.close(ot_ssh_fd)
                ot_ssh_fd = -1

        # 7. A teljes, előre elrejtett fa atomi rácsatolása a megnyitott target_fd-re
        verified_id: Optional[int] = None
        try:
            ops.move_mount_fd(ot_fd, target_fd)
            verified_id = ops.get_mount_id(ot_fd)
        except OSError:
            _err_msg("a Könyvtár csatolása nem sikerült")
            return RC_FAILED
        finally:
            os.close(ot_fd)
            ot_fd = -1
            os.close(target_fd)
            target_fd = -1

        # 8. Utólagos ellenőrzés: mount_id + mountinfo + (dev, ino) + 1023:1023 gazda + nincs Linux SSH-propagáció
        verify_ok = False
        bad_owner_after: Optional[tuple[int, int]] = None
        try:
            vfd = os.open(LIBRARY_NAME, _DIR_OPEN_FLAGS, dir_fd=media0_fd)
            try:
                vst = os.fstat(vfd)
                v_mnt_id = ops.get_mount_id(vfd)
                if verified_id is None:
                    verified_id = v_mnt_id
                post_entries = read_mountinfo(mountinfo_path)
                post_lib = find_mount_at(post_entries, expected_target)
                post_ssh = find_mount_at(post_entries, expected_ssh_target)
                post_linux_ssh = find_mount_at(post_entries, expected_lib + "/" + SSH_HIDE_DIR)
                owner_ok = vst.st_uid == MEDIA_RW_UID and vst.st_gid == MEDIA_RW_GID
                if not owner_ok:
                    bad_owner_after = (vst.st_uid, vst.st_gid)
                if (
                    (vst.st_dev, vst.st_ino) == lib_id
                    and owner_ok
                    and post_lib is not None
                    and is_our_library_mount(post_lib, expected_dev, expected_root, expected_fstype)
                    and post_lib.is_idmapped
                    and (verified_id is None or post_lib.mount_id == verified_id)
                    and (v_mnt_id is None or post_lib.mount_id == v_mnt_id)
                    and post_ssh is not None
                    and is_our_ssh_hide_mount(post_ssh)
                    and not (post_linux_ssh is not None and is_our_ssh_hide_mount(post_linux_ssh))
                ):
                    verify_ok = True
            finally:
                os.close(vfd)
        except OSError:
            verify_ok = False

        if not verify_ok:
            _cleanup_mounted_by_id(
                ops,
                media0_fd,
                verified_id,
                expected_dev,
                expected_root,
                expected_fstype,
                expected_target,
                mountinfo_path,
                expected_lib=expected_lib,
                expected_src_shared=src_shared_group,
                expected_lib_id=lib_id,
                expected_ssh_id=ssh_src_id,
            )
            if bad_owner_after is not None:
                _err_msg(
                    f"a Könyvtár gazdája a csatoláson át {bad_owner_after[0]}:{bad_owner_after[1]} "
                    f"(várt: {MEDIA_RW_UID}:{MEDIA_RW_GID}) – leválasztva"
                )
            else:
                _err_msg("a Könyvtár csatolása nem a várt helyre került – leválasztva")
            return RC_FAILED

        return RC_OK
    finally:
        for fd in (tmpfs_fd, ot_ssh_fd, ot_fd, target_fd, media0_fd, ssh_src_fd, lib_fd, home_fd):
            if fd >= 0:
                with contextlib.suppress(OSError):
                    os.close(fd)


def _fork_probe_as_media_rw(target_fd: int, probe_name: str) -> tuple[bool, Optional[tuple[int, int]], str]:
    """Külön folyamatban 1023:1023-ra vált (kiegészítő csoportok nélkül), és O_EXCL fájlt hoz létre."""
    read_fd, write_fd = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            os.close(read_fd)
            os.setgroups([])
            os.setgid(MEDIA_RW_GID)
            os.setuid(MEDIA_RW_UID)
            if (
                os.getuid() != MEDIA_RW_UID
                or os.geteuid() != MEDIA_RW_UID
                or os.getgid() != MEDIA_RW_GID
                or os.getegid() != MEDIA_RW_GID
                or os.getgroups()
            ):
                os.write(write_fd, b"E:1:id-drop-failed")
                os._exit(1)
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
            pfd = os.open(probe_name, flags, 0o600, dir_fd=target_fd)
            try:
                os.write(pfd, b"ok")
                st = os.fstat(pfd)
            finally:
                os.close(pfd)
            os.write(write_fd, f"OK:{st.st_dev}:{st.st_ino}".encode("ascii"))
            os._exit(0)
        except OSError as e:
            err_no = e.errno or 0
            msg = f"E:{err_no}:{os.strerror(err_no)}".encode("utf-8", errors="replace")[:200]
            with contextlib.suppress(OSError):
                os.write(write_fd, msg)
            os._exit(1)
        except BaseException:
            with contextlib.suppress(OSError):
                os.write(write_fd, b"E:0:unexpected")
            os._exit(1)

    os.close(write_fd)
    raw = b""
    try:
        while len(raw) < 256:
            chunk = os.read(read_fd, 256 - len(raw))
            if not chunk:
                break
            raw += chunk
    finally:
        os.close(read_fd)
        with contextlib.suppress(ChildProcessError):
            os.waitpid(pid, 0)
    text = raw.decode("utf-8", errors="replace").strip()
    if text.startswith("OK:"):
        parts = text.split(":")
        if len(parts) == 3:
            try:
                return (True, (int(parts[1]), int(parts[2])), "")
            except ValueError:
                pass
        return (True, None, "")
    if text.startswith("E:"):
        parts = text.split(":", 2)
        return (False, None, parts[2] if len(parts) == 3 else text)
    return (False, None, "a próba-folyamat váratlanul leállt")


def cmd_probe(
    home: str,
    uid_u: int,
    gid_u: int,
    *,
    mountinfo_path: str = DEFAULT_MOUNTINFO,
    probe_runner: Optional[Callable[[int, str], tuple[bool, Optional[tuple[int, int]], str]]] = None,
) -> int:
    """Valódi írás-ellenőrzés 1023:1023-ként a csatolt Könyvtárban (Android ébresztése nélkül)."""
    runner = probe_runner or _fork_probe_as_media_rw
    canon_home = _validate_home_arg(home)
    if canon_home is None:
        _err_msg("a felhasználó home útvonala nem biztonságos – nincs próba")
        return RC_FAILED

    try:
        home_fd = _open_abs_dir_nofollow(canon_home)
    except OSError:
        _err_msg("a felhasználó home útvonala nem biztonságos (symlink) – nincs próba")
        return RC_FAILED

    media0_fd = -1
    lib_fd = -1
    target_fd = -1
    try:
        home_st = os.fstat(home_fd)
        if not stat.S_ISDIR(home_st.st_mode) or home_st.st_uid not in (uid_u, 0):
            _err_msg("a felhasználó home mappájának tulajdonosa nem várt – nincs próba")
            return RC_FAILED

        media0_fd_opt, unsafe = _walk_open_nofollow(home_fd, MEDIA0_COMPONENTS, _media0_owner_ok(uid_u))
        if unsafe:
            _err_msg("a Waydroid adatkönyvtár útvonala nem biztonságos (symlink) – nincs próba")
            return RC_FAILED
        if media0_fd_opt is None:
            return RC_ABSENT
        media0_fd = media0_fd_opt

        expected_lib = canon_home + "/" + LIBRARY_NAME
        expected_target = canon_home + "/" + "/".join(MEDIA0_COMPONENTS) + "/" + LIBRARY_NAME
        expected_ssh_target = expected_target + "/" + SSH_HIDE_DIR
        entries = read_mountinfo(mountinfo_path)
        src_info = resolve_expected_source(entries, expected_lib)
        if src_info is None:
            _err_msg("a Könyvtár forrás csatolási pontja nem található – nincs próba")
            return RC_FAILED
        expected_dev, expected_root, expected_fstype, _ = src_info

        existing = find_mount_at(entries, expected_target)
        if existing is None:
            return RC_ABSENT
        if not is_our_library_mount(existing, expected_dev, expected_root, expected_fstype):
            _err_msg("a csatolási pont idegen csatolás")
            return RC_FAILED
        if not existing.is_idmapped:
            _err_msg("a Könyvtár sima (ID-leképezés nélküli) csatolás, Androidból nem írható")
            return RC_FAILED
        ssh_entry = find_mount_at(entries, expected_ssh_target)
        if ssh_entry is None or not is_our_ssh_hide_mount(ssh_entry):
            _err_msg("a Könyvtár/SSH nincs biztonságosan elrejtve Androidból")
            return RC_FAILED
        linux_ssh = find_mount_at(entries, expected_lib + "/" + SSH_HIDE_DIR)
        if linux_ssh is not None and is_our_ssh_hide_mount(linux_ssh):
            _err_msg("a Könyvtár/SSH elrejtése átterjedt Linuxra")
            return RC_FAILED

        lib_fd_opt, lib_unsafe = _walk_open_nofollow(home_fd, (LIBRARY_NAME,), lambda _i, st: st.st_uid == uid_u)
        if lib_unsafe or lib_fd_opt is None:
            _err_msg("a Könyvtár forrásmappája hiányzik vagy nem biztonságos")
            return RC_FAILED
        lib_fd = lib_fd_opt
        lib_st = os.fstat(lib_fd)
        lib_id = (lib_st.st_dev, lib_st.st_ino)

        try:
            target_fd = os.open(LIBRARY_NAME, _DIR_OPEN_FLAGS, dir_fd=media0_fd)
        except OSError:
            _err_msg("a csatolási pont nem biztonságos (symlink)")
            return RC_FAILED
        t_st = os.fstat(target_fd)
        if (t_st.st_dev, t_st.st_ino) != lib_id:
            _err_msg("a Könyvtár csatolása nem a várt forrásra mutat")
            return RC_FAILED
        if t_st.st_uid != MEDIA_RW_UID or t_st.st_gid != MEDIA_RW_GID:
            _err_msg(
                f"a Könyvtár gazdája a csatoláson át {t_st.st_uid}:{t_st.st_gid} "
                f"(várt: {MEDIA_RW_UID}:{MEDIA_RW_GID})"
            )
            return RC_FAILED

        probe_name = f".pth-probe-{os.getpid()}-{secrets.token_hex(8)}"
        try:
            ok, file_id, err_txt = runner(target_fd, probe_name)
            if not ok:
                _err_msg(f"a Könyvtár nem írható 1023:1023-ként ({err_txt})")
                return RC_FAILED
            try:
                lst = os.stat(probe_name, dir_fd=lib_fd, follow_symlinks=False)
            except OSError as e:
                _err_msg(f"a próbafájl nem található Linux oldalon ({os.strerror(e.errno or 0)})")
                return RC_FAILED
            if not stat.S_ISREG(lst.st_mode):
                _err_msg("a próbafájl Linux oldalon nem szabályos fájl")
                return RC_FAILED
            if file_id is not None and (lst.st_dev, lst.st_ino) != file_id:
                _err_msg("a próbafájl Linux oldali inode-ja nem egyezik")
                return RC_FAILED
            if lst.st_uid != uid_u or lst.st_gid != gid_u:
                _err_msg(
                    f"a próbafájl tulajdonosa Linux oldalon {lst.st_uid}:{lst.st_gid} "
                    f"(várt: {uid_u}:{gid_u})"
                )
                return RC_FAILED
            return RC_OK
        finally:
            try:
                chk = os.stat(probe_name, dir_fd=lib_fd, follow_symlinks=False)
                if stat.S_ISREG(chk.st_mode):
                    os.unlink(probe_name, dir_fd=lib_fd)
            except FileNotFoundError:
                pass
            except OSError:
                _err_msg("figyelem: a próbafájl törlése sikertelen")
    finally:
        for fd in (target_fd, lib_fd, media0_fd, home_fd):
            if fd >= 0:
                with contextlib.suppress(OSError):
                    os.close(fd)


def cmd_umount(
    home: str,
    uid_u: int,
    *,
    mountinfo_path: str = DEFAULT_MOUNTINFO,
    ops: Optional[MountOps] = None,
    retry_sleep: Callable[[float], None] = time.sleep,
) -> int:
    ops = ops or MountOps()
    canon_home = _validate_home_arg(home)
    if canon_home is None:
        _err_msg("a csatolási pont útvonala nem biztonságos (symlink) – nincs leválasztás")
        return RC_FAILED

    try:
        home_fd = _open_abs_dir_nofollow(canon_home)
    except OSError:
        _err_msg("a csatolási pont útvonala nem biztonságos (symlink) – nincs leválasztás")
        return RC_FAILED

    media0_fd = -1
    try:
        home_st = os.fstat(home_fd)
        if not stat.S_ISDIR(home_st.st_mode) or home_st.st_uid not in (uid_u, 0):
            _err_msg("a csatolási pont útvonala nem biztonságos (symlink) – nincs leválasztás")
            return RC_FAILED
        media0_fd_opt, unsafe = _walk_open_nofollow(home_fd, MEDIA0_COMPONENTS, _media0_owner_ok(uid_u))
        if unsafe:
            _err_msg("a csatolási pont útvonala nem biztonságos (symlink) – nincs leválasztás")
            return RC_FAILED
        if media0_fd_opt is None:
            return RC_OK
        media0_fd = media0_fd_opt

        expected_lib = canon_home + "/" + LIBRARY_NAME
        expected_target = canon_home + "/" + "/".join(MEDIA0_COMPONENTS) + "/" + LIBRARY_NAME
        entries = read_mountinfo(mountinfo_path)
        src_info = resolve_expected_source(entries, expected_lib)
        if src_info is None:
            _err_msg("a Könyvtár forrás csatolási pontja nem található – nincs leválasztás")
            return RC_FAILED
        expected_dev, expected_root, expected_fstype, src_shared_group = src_info

        # Opcionális inode-referencia a visszazárás ellenőrzéséhez (hiánya nem akadályozza a leválasztást)
        expected_lib_id: Optional[tuple[int, int]] = None
        expected_ssh_id: Optional[tuple[int, int]] = None
        lfd, l_unsafe = _walk_open_nofollow(home_fd, (LIBRARY_NAME,), lambda _i, st: st.st_uid == uid_u)
        if not l_unsafe and lfd is not None:
            try:
                lst = os.fstat(lfd)
                expected_lib_id = (lst.st_dev, lst.st_ino)
                sfd, s_unsafe = _walk_open_nofollow(lfd, (SSH_HIDE_DIR,), lambda _i, st: st.st_uid == uid_u)
                if not s_unsafe and sfd is not None:
                    try:
                        sst = os.fstat(sfd)
                        expected_ssh_id = (sst.st_dev, sst.st_ino)
                    finally:
                        os.close(sfd)
            finally:
                os.close(lfd)

        return _umount_verified_pair(
            ops,
            media0_fd,
            expected_target,
            expected_dev,
            expected_root,
            expected_fstype,
            mountinfo_path,
            expected_lib=expected_lib,
            expected_src_shared=src_shared_group,
            expected_lib_id=expected_lib_id,
            expected_ssh_id=expected_ssh_id,
            retry_sleep=retry_sleep,
        )
    finally:
        if media0_fd >= 0:
            os.close(media0_fd)
        os.close(home_fd)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Biztonságos Könyvtár csatolás Androidhoz")
    p.add_argument("action", choices=("mount", "umount", "probe"))
    p.add_argument("--user", required=True)
    p.add_argument("--home", required=True)
    p.add_argument("--uid", required=True, type=int)
    p.add_argument("--gid", required=True, type=int)
    p.add_argument("--mountinfo", default=DEFAULT_MOUNTINFO)
    return p.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    if not _USER_RE.match(args.user):
        _err_msg("érvénytelen felhasználónév")
        return RC_ERROR
    if args.uid < 0 or args.gid < 0:
        _err_msg("érvénytelen felhasználói azonosító")
        return RC_ERROR
    if args.action == "mount":
        return cmd_mount(args.home, args.uid, args.gid, mountinfo_path=args.mountinfo)
    if args.action == "probe":
        return cmd_probe(args.home, args.uid, args.gid, mountinfo_path=args.mountinfo)
    return cmd_umount(args.home, args.uid, mountinfo_path=args.mountinfo)


if __name__ == "__main__":
    sys.exit(main())
