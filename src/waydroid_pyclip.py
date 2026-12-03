#!/usr/bin/env python3
"""Pi5 Touch Home – Wayland vágólap-híd a Waydroid clipboard_manager számára.

A Waydroid beépített clipboard_manager szolgáltatása a `pyclip` modult keresi
(`pyclip.copy(value)` és `pyclip.paste()`). Mivel az Ubuntu tárolóban nincs
`python3-pyclip`, ez a modul a `wl-clipboard` (`wl-copy`, `wl-paste`) segítségével
valósítja meg ugyanezt az interfészt Wayland alatt.
"""
import os
import subprocess

WL_COPY = os.environ.get("PTH_WL_COPY", "wl-copy")
WL_PASTE = os.environ.get("PTH_WL_PASTE", "wl-paste")


def _wayland_env():
    env = dict(os.environ)
    env.setdefault("LC_ALL", "C")
    env.setdefault("LANG", "C")
    if not env.get("XDG_RUNTIME_DIR"):
        env["XDG_RUNTIME_DIR"] = f"/run/user/{os.getuid()}"
    if not env.get("WAYLAND_DISPLAY"):
        env["WAYLAND_DISPLAY"] = "wayland-0"
    return env


def copy(data):
    """Szöveg másolása a Linux Wayland vágólapra (Android -> Linux)."""
    if data is None:
        text = ""
    elif isinstance(data, (bytes, bytearray)):
        text = bytes(data).decode("utf-8", errors="replace")
    else:
        text = str(data)

    wl_copy = os.environ.get("PTH_WL_COPY", WL_COPY)
    env = _wayland_env()
    try:
        if text == "":
            subprocess.run(
                [wl_copy, "--clear"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2.0,
                env=env,
            )
            return
        # Fontos: a wl-copy háttérfolyamatot indít a Wayland kiválasztás kiszolgálására,
        # ezért stdout/stderr MINDIG DEVNULL kell legyen (különben a pipe blokkolna).
        subprocess.run(
            [wl_copy, "--type", "text/plain;charset=utf-8"],
            input=text.encode("utf-8"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2.0,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


def paste():
    """Szöveg olvasása a Linux Wayland vágólapról (Linux -> Android). Mindig str-t ad."""
    wl_paste = os.environ.get("PTH_WL_PASTE", WL_PASTE)
    env = _wayland_env()
    try:
        lt = subprocess.run(
            [wl_paste, "--list-types"],
            capture_output=True, text=True, timeout=1.5, env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if lt.returncode != 0 or not lt.stdout:
        return ""

    types = [t.strip() for t in lt.stdout.splitlines() if t.strip()]
    chosen = None
    for cand in ("text/plain;charset=utf-8", "text/plain", "UTF8_STRING", "STRING"):
        if cand in types:
            chosen = cand
            break
    if chosen is None:
        chosen = next((t for t in types if t.startswith("text/")), None)
    if chosen is None:
        return ""

    try:
        r = subprocess.run(
            [wl_paste, "--no-newline", "--type", chosen],
            capture_output=True, timeout=1.5, env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if r.returncode != 0:
        return ""
    return r.stdout.decode("utf-8", errors="replace")
