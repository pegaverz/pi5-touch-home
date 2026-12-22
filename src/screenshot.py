#!/usr/bin/env python3
"""Pi5 Touch Home – képernyőkép mentése a ~/Könyvtár/Képernyőképek mappába (grim)."""
import datetime
import os
import subprocess

import settings as pth_settings

FOLDER = "Képernyőképek"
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
