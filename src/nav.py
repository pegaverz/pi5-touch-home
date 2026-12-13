#!/usr/bin/env python3
"""Pi5 Touch Home – ablakfüggő navigáció (Android / Launcher / egyéb appok).

Az aktív ablakot a wlroots foreign-toplevel protokollon (wlrctl) keresztül
ellenőrzi. Ha Android-ablak (Waydroid / waydroid.*) van előtérben, a
root segéden (pi5-touch-home-root waydroid-back) keresztül küldi a
KEYCODE_BACK eseményt; más ablakoknál a korábbi működés marad (Launcher:
Escape, egyéb ablakok: Alt+Left).

Teljes képernyőben (sáv és fejléc nélkül) a Vissza és a felső / alsó szélről húzás
előbb a teljes képernyőből lép ki (nav.py back | edge-top | edge-bottom).
"""
import os
import subprocess
import sys
import time

try:
    import android as pth_android
    import fullscreen_watch as pth_fs
    import toplevels as pth_toplevels
    import waybar_nav as pth_waybar_nav
except ImportError:  # pragma: no cover - izolált tesztkörnyezet
    pth_android = None
    pth_fs = None
    pth_toplevels = None
    pth_waybar_nav = None

WLRCTL = os.environ.get("PTH_WLRCTL", "wlrctl")
WTYPE = os.environ.get("PTH_WTYPE", "wtype")
ROOT_HELPER = os.environ.get("PTH_ROOT_HELPER", "/opt/pi5-touch-home/pi5-touch-home-root")
LAUNCHER_APP_ID = "io.pi5touchhome.Launcher"
# A waydroid-back kliens legfeljebb 12 mp-ig vár a démon válaszára; ennél tovább várunk,
# hogy a sudo/kliens ne haljon meg egy már elküldött, de még nem visszaigazolt Vissza közben.
WAYDROID_BACK_TIMEOUT_S = 16.0


def is_android_app_id(app_id):
    """Igaz, ha az app_id Waydroid / Android ablakot jelöl."""
    if pth_toplevels is not None:
        return pth_toplevels.is_android_app_id(app_id)
    aid = str(app_id or "").strip().lower()
    return aid == "waydroid" or aid.startswith("waydroid.")


def active_toplevel_ex(wlrctl_bin=None):
    """Aktív toplevel lekérdezése: (állapot, app_id, title).

    állapot: "ok" (van aktív ablak), "empty" (a lista üres – pl. a skipTaskbar-os
    Launcher vagy az asztal van elöl) vagy "error" (a wlrctl hibázott / nem válaszolt).
    """
    try:
        r = subprocess.run(
            [wlrctl_bin or WLRCTL, "toplevel", "list", "state:active"],
            capture_output=True, text=True, timeout=2.0,
            env=dict(os.environ, LC_ALL="C", LANG="C"),
        )
    except (OSError, subprocess.TimeoutExpired):
        return "error", None, ""
    if r.returncode != 0:
        return "error", None, ""
    for line in (r.stdout or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if ":" in s:
            aid, title = s.split(":", 1)
            return "ok", aid.strip(), title.strip()
        return "ok", s, ""
    return "empty", None, ""


def active_toplevel(wlrctl_bin=None):
    """Visszaadja az aktív toplevel (app_id, title) párját, vagy (None, '')."""
    _st, aid, title = active_toplevel_ex(wlrctl_bin=wlrctl_bin)
    return aid, title


def _run_cmd(cmd, timeout=3.0):
    try:
        r = subprocess.run(cmd, timeout=timeout)
        return r.returncode
    except (OSError, subprocess.TimeoutExpired):
        return 1


def active_fullscreen_window():
    """Az aktív ablak, ha valódi (labwc) teljes képernyős – különben None."""
    if pth_toplevels is None:
        return None
    w = pth_toplevels.active_window(pth_toplevels.list_windows())
    return w if w and w.get("fullscreen") else None


def exit_fullscreen(win):
    """Kilépés a teljes képernyőből (az ablak marad); az Android figyelő tudomásul veszi,
    hogy a felhasználó lépett ki, így az nem kapcsolja vissza magától."""
    is_android = is_android_app_id(win.get("app_id"))
    fixed = is_android and pth_android is not None and pth_android.is_fixed_window()
    if is_android and not fixed and pth_android is not None and not os.environ.get("PTH_TEST"):
        pth_android.touch_runtime_state()
    ok = pth_toplevels.set_window_fullscreen(win, on=False)
    if pth_fs is not None and is_android:
        pth_fs.write_state(pth_fs.note_manual_exit(pth_fs.read_state()))
    if ok and is_android and not fixed and pth_android is not None and not os.environ.get("PTH_TEST"):
        time.sleep(0.1)
        pth_android.restore_window_mode()
    return 0 if ok else 1


def edge_gesture(edge, wtype_bin=None):
    """Felső / alsó szélről húzás: teljes képernyőben kilépés belőle, különben a régi
    működés (felső: Escape, alsó: Kezdőlap)."""
    win = active_fullscreen_window()
    if win is not None:
        return exit_fullscreen(win)
    wt = wtype_bin or WTYPE
    if edge == "top":
        return _run_cmd([wt, "-k", "Escape"], timeout=2.0)
    return _run_cmd([wt, "-M", "logo", "-k", "h", "-m", "logo"], timeout=2.0)


def go_back(from_keybind=False, wlrctl_bin=None, wtype_bin=None, root_helper=None):
    """Kontextusfüggő Vissza művelet az aktív ablak alapján.

    Android ablak → waydroid-back; Launcher (vagy üres aktív lista, mert a Launcher
    skipTaskbar-os) → Escape; más app → Alt+Left. Ha a wlrctl hibázik, egyszer
    újrapróbálja, és ha akkor sem tudni, mi van elöl, nem küld semmit (rossz ablakba
    küldött Escape / Alt+Left / Android Vissza rosszabb, mint egy elmaradt lépés).
    """
    if pth_waybar_nav is not None and not os.environ.get("PTH_TEST") and wlrctl_bin is None:
        try:
            if pth_waybar_nav.read_launcher_state().get("qs_open"):
                if pth_waybar_nav._activate_launcher_action("close-quick-settings") == 0:
                    return 0
        except OSError:
            pass
    st, app_id, _ = active_toplevel_ex(wlrctl_bin=wlrctl_bin)
    if st == "error":
        time.sleep(0.1)
        st, app_id, _ = active_toplevel_ex(wlrctl_bin=wlrctl_bin)
    if st == "error":
        print("nav.py: az aktív ablak nem kérdezhető le (wlrctl hiba), Vissza kihagyva", file=sys.stderr)
        return 1
    fs_win = active_fullscreen_window()
    if fs_win is not None:
        if (is_android_app_id(fs_win.get("app_id")) and pth_fs is not None
                and pth_fs.read_state().get("auto")):
            # Az app maga kérte a teljes képernyőt (pl. YouTube videó): az ablak azonnal
            # visszaáll, és az Android is megkapja a Vissza-t (az app is kilép a módjából)
            exit_fullscreen(fs_win)
            return _run_cmd(["sudo", "-n", root_helper or ROOT_HELPER, "waydroid-back"],
                            timeout=WAYDROID_BACK_TIMEOUT_S)
        return exit_fullscreen(fs_win)
    if is_android_app_id(app_id):
        return _run_cmd(["sudo", "-n", root_helper or ROOT_HELPER, "waydroid-back"],
                        timeout=WAYDROID_BACK_TIMEOUT_S)

    if from_keybind:
        time.sleep(0.15)
    wt = wtype_bin or WTYPE
    if st == "empty" or app_id == LAUNCHER_APP_ID:
        return _run_cmd([wt, "-k", "Escape"], timeout=2.0)
    return _run_cmd([wt, "-M", "alt", "-k", "Left", "-m", "alt"], timeout=2.0)


def main(argv):
    if len(argv) >= 2 and argv[1] == "back":
        from_kb = "--from-keybind" in argv[2:]
        return go_back(from_keybind=from_kb)
    if len(argv) == 2 and argv[1] in ("edge-top", "edge-bottom"):
        return edge_gesture(argv[1].split("-", 1)[1])
    print("Használat: nav.py back [--from-keybind] | edge-top | edge-bottom", file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv))
