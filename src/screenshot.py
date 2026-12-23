#!/usr/bin/env python3
"""Pi5 Touch Home – képernyőkép mentése a ~/Könyvtár/Képek/Képernyőkép mappába (grim).

`screenshot.py migrate`: a korábbi ~/Könyvtár/Képernyőképek képeinek áthelyezése (a config.sh hívja,
a felhasználó jogán).
"""
import datetime
import os
import subprocess
import sys

import settings as pth_settings

FOLDER = os.path.join("Képek", "Képernyőkép")
OLD_FOLDER = "Képernyőképek"
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
TIMEOUT_S = 10.0


def folder(root=None):
    return root or os.path.join(pth_settings.library_dir(), FOLDER)


def target_path(root=None, now=None):
    """Dátumos, még nem létező fájlnév."""
    now = now or datetime.datetime.now()
    base = os.path.join(folder(root), f"Képernyőkép {now:%Y-%m-%d %H-%M-%S}")
    path, n = base + ".png", 2
    while os.path.exists(path):
        path, n = f"{base} ({n}).png", n + 1
    return path


def take(root=None, now=None, run=subprocess.run):
    """Elmenti a teljes képernyőt. A kész fájl útvonala, vagy None. Félkész fájl nem marad."""
    path = target_path(root, now)
    tmp = os.path.join(os.path.dirname(path), f".{os.path.basename(path)}.tmp")
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        r = run(["grim", "-t", "png", tmp], capture_output=True, timeout=TIMEOUT_S)
        if r.returncode == 0 and os.path.getsize(tmp) > 0:
            os.replace(tmp, path)
            return path
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        os.unlink(tmp)
    except OSError:
        pass
    return None


def _move_no_overwrite(src, dst_dir):
    """Áthelyezés felülírás nélkül: foglalt névnél „név (2).png”. Az os.link meglévő célra hibát ad,
    így a közben létrejövő fájl sem veszhet el."""
    stem, ext = os.path.splitext(os.path.basename(src))
    n = 1
    while True:
        dst = os.path.join(dst_dir, f"{stem}{ext}" if n == 1 else f"{stem} ({n}){ext}")
        try:
            os.link(src, dst, follow_symlinks=False)
        except FileExistsError:
            n += 1
            continue
        os.unlink(src)
        return dst


def migrate_old(library=None):
    """A régi mappa képei az újba; a régi mappa csak akkor tűnik el, ha üres maradt.
    Visszaadja az áthelyezett képek számát."""
    library = library or pth_settings.library_dir()
    old, new = os.path.join(library, OLD_FOLDER), os.path.join(library, FOLDER)
    if os.path.islink(old) or not os.path.isdir(old):
        return 0
    os.makedirs(new, exist_ok=True)
    moved = 0
    for name in sorted(os.listdir(old)):
        path = os.path.join(old, name)
        if (name.startswith(".") or not name.lower().endswith(IMAGE_EXTS)
                or os.path.islink(path) or not os.path.isfile(path)):
            continue
        try:
            _move_no_overwrite(path, new)
            moved += 1
        except OSError as e:
            print(f"nem helyezhető át: {name}: {e.strerror}", file=sys.stderr)
    try:
        os.rmdir(old)
    except OSError:
        pass
    return moved


if __name__ == "__main__":
    if sys.argv[1:] != ["migrate"]:
        print("Használat: screenshot.py migrate", file=sys.stderr)
        sys.exit(64)
    count = migrate_old()
    if count:
        print(f"{count} képernyőkép áthelyezve: {pth_settings.LIBRARY_NAME}/{FOLDER}")
