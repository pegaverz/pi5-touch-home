#!/usr/bin/env python3
"""Pi5 Touch Home – rendszerszintű sötét / világos mód szinkronizálása az appokhoz.

Szinkronizálja:
  - GTK/Linux appok és xdg-desktop-portal (Chromium + PWA-k):
    org.gnome.desktop.interface color-scheme ('prefer-dark' / 'default')
    és gtk-theme ('Adwaita-dark' / 'Adwaita')
  - Android (Waydroid):
    cmd uimode night yes / no (csak ha a konténer fut; álló vagy alvó
    konténert nem indít el / nem ébreszt fel, azok indításkor / ébredéskor
    kapják meg a helyes állapotot)

GTK nélkül is importálható, és hiba esetén soha nem dob kivételt (ha egy app vagy
szolgáltatás nem támogatja, békén marad).
"""
import os
import subprocess
import sys
import threading

import android as pth_android
import android_sleep as pth_android_sleep
import design as pth_design
import settings as pth_settings

ROOT_HELPER = "/opt/pi5-touch-home/pi5-touch-home-root"
_SCHEMA = "org.gnome.desktop.interface"

_WORK_LOCK = threading.Lock()
_WORK_RUNNING = False
_PENDING = None


def gtk_values(theme_name):
    """Visszaadja a (color-scheme, gtk-theme) párost a 'dark' / 'light' témához."""
    if theme_name == "dark":
        return "prefer-dark", "Adwaita-dark"
    return "default", "Adwaita"


def android_night_arg(theme_name):
    """Visszaadja a 'yes' / 'no' értéket a Waydroid cmd uimode night számára."""
    return "yes" if theme_name == "dark" else "no"


def _default_run(cmd, timeout=5, env=None):
    merged_env = dict(os.environ, LC_ALL="C", LANG="C")
    if env:
        merged_env.update(env)
    try:
        r = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            cmd, capture_output=True, text=True, timeout=timeout, env=merged_env,
        )
        return r.returncode, r.stdout or "", r.stderr or ""
    except (OSError, subprocess.SubprocessError):
        return 1, "", ""


def _android_state(cgroup_root="/sys/fs/cgroup"):
    st = pth_android_sleep.read_cgroup_waydroid_state(cgroup_root)
    if st in ("RUNNING", "FROZEN", "STOPPED"):
        return st
    if cgroup_root and os.path.isdir(cgroup_root):
        return "STOPPED"
    return None


def apply_gtk_theme(theme_name, env=None, run_fn=None):
    """Beállítja a GTK / xdg-desktop-portal sötét vagy világos módját gsettings-szel."""
    if run_fn is None and os.environ.get("PTH_TEST"):
        return False
    runner = run_fn or _default_run
    scheme, gtk_theme = gtk_values(theme_name)
    all_ok = True
    for key, want in (("color-scheme", scheme), ("gtk-theme", gtk_theme)):
        rc_g, out_g, _ = runner(["gsettings", "get", _SCHEMA, key], timeout=5, env=env)
        cur = out_g.strip().strip("'\"") if rc_g == 0 else None
        if cur == want:
            continue
        rc_s, _, _ = runner(["gsettings", "set", _SCHEMA, key, want], timeout=5, env=env)
        if rc_s != 0:
            all_ok = False
    return all_ok


def apply_android_theme(
    theme_name,
    root_helper=ROOT_HELPER,
    is_installed_fn=None,
    state_fn=None,
    run_fn=None,
):
    """Beállítja az Android éjszakai módot a root segéden át, ha a Waydroid éppen fut."""
    if run_fn is None and state_fn is None and os.environ.get("PTH_TEST"):
        return True
    installed = is_installed_fn if is_installed_fn is not None else pth_android.is_installed
    try:
        if not installed():
            return True
    except Exception:
        return False
    if not root_helper or (run_fn is None and not os.path.isfile(root_helper)):
        return False
    get_state = state_fn if state_fn is not None else _android_state
    try:
        st = get_state()
    except Exception:
        st = None
    if st in ("STOPPED", "FROZEN"):
        return True
    runner = run_fn or _default_run
    arg = android_night_arg(theme_name)
    rc, _, _ = runner(["sudo", "-n", root_helper, "waydroid-night", arg], timeout=20, env=None)
    return rc == 0


def sync_system_theme(theme_name, include_android=True):
    """Szinkronizálja a GTK/portal és opcionálisan az Android éjszakai módot."""
    tname = "dark" if theme_name == "dark" else "light"
    ok_gtk = apply_gtk_theme(tname)
    ok_and = apply_android_theme(tname) if include_android else True
    return ok_gtk and ok_and


def sync_system_theme_async(theme_name, include_android=True, sync_fn=None):
    """Háttérszálon, sorosítva alkalmazza a legutóbbi kért rendszertémát."""
    global _WORK_RUNNING, _PENDING
    tname = "dark" if theme_name == "dark" else "light"
    fn = sync_fn or sync_system_theme
    with _WORK_LOCK:
        _PENDING = (tname, bool(include_android), fn)
        if _WORK_RUNNING:
            return
        _WORK_RUNNING = True

    def _worker():
        global _WORK_RUNNING, _PENDING
        while True:
            with _WORK_LOCK:
                job = _PENDING
                _PENDING = None
                if job is None:
                    _WORK_RUNNING = False
                    return
            t_cur, inc_and, run_sync = job
            try:
                run_sync(t_cur, include_android=inc_and)
            except Exception as e:
                sys.stderr.write(f"system_theme worker hiba: {e}\n")

    threading.Thread(target=_worker, daemon=True).start()


def sync_from_settings(cfg=None, include_android=True, async_mode=False):
    """Kiolvasott beállításokból (közös témaforrás) szinkronizálja a rendszertémát."""
    if cfg is None:
        cfg = pth_settings.load()
    tname = pth_design.resolve_current_theme(cfg)
    if async_mode:
        sync_system_theme_async(tname, include_android=include_android)
        return True
    return sync_system_theme(tname, include_android=include_android)


def _cli(argv):
    if len(argv) < 2:
        print("Használat: system_theme.py sync [--no-android] | apply light|dark [--no-android]",
              file=sys.stderr)
        return 64
    cmd = argv[1]
    inc_and = "--no-android" not in argv[2:]
    if cmd == "sync":
        sync_from_settings(include_android=inc_and, async_mode=False)
        return 0
    if cmd == "apply" and len(argv) >= 3 and argv[2] in ("light", "dark"):
        sync_system_theme(argv[2], include_android=inc_and)
        return 0
    return 64


if __name__ == "__main__":
    sys.exit(_cli(sys.argv))
