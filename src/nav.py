#!/usr/bin/env python3
"""Pi5 Touch Home – ablakfüggő navigáció (Android / Launcher / egyéb appok).

Az aktív ablakot a wlroots foreign-toplevel protokollon (wlrctl) keresztül
ellenőrzi. Ha Android-ablak (Waydroid / waydroid.*) van előtérben, a
root segéden (pi5-touch-home-root waydroid-back) keresztül küldi a
KEYCODE_BACK eseményt; más ablakoknál a korábbi működés marad (Launcher:
Escape, egyéb ablakok: Alt+Left).

Ha a saját képernyő-billentyűzet nyitva van, a Vissza csak azt zárja be.

Szélmozdulatok (lisgd): bal és jobb szélről be = Vissza (Chromiumban nem, ott a böngésző saját
húzása lép), alulról fel = mindig Kezdőlap (edge-bottom; megállva az Appváltó, azt a live_home.py adja), felülről le = csak a teljes képernyőből
lép ki (edge-top).
"""
import os
import subprocess
import sys
import time

try:
    import android as pth_android
    import event_log as pth_event_log
    import fullscreen_watch as pth_fs
    import toplevels as pth_toplevels
    import waybar_nav as pth_waybar_nav
except ImportError:  # pragma: no cover - izolált tesztkörnyezet
    pth_android = None
    pth_event_log = None
    pth_fs = None
    pth_toplevels = None
    pth_waybar_nav = None

# Az Android saját kezdőképernyője: csak ez jelenti biztosan, hogy az app kilépett. Az ismeretlen
# („none”), a rendszer-párbeszéd ("android") és az értesítési sáv ("com.android.systemui") nem.
_ANDROID_HOME_PKGS = frozenset({
    "com.android.launcher3", "org.lineageos.trebuchet",
    "com.google.android.apps.nexuslauncher",
})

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
        r = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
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
        r = subprocess.run(cmd, timeout=timeout)  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
        return r.returncode
    except (OSError, subprocess.TimeoutExpired):
        return 1


def active_fullscreen_window():
    """Az aktív ablak, ha valódi (labwc) teljes képernyős – különben None."""
    if pth_toplevels is None:
        return None
    w = pth_toplevels.active_window(pth_toplevels.list_windows())
    return w if w and w.get("fullscreen") else None


ROOT_BACK_TRIES = 8       # ennyiszer nézzük meg a Vissza után, kilépett-e az Android-app
ROOT_BACK_STEP_S = 0.045
BACK_FS_WAIT_S = 1.8     # lassú Android-appnál se jelölje hamisan kézi kilépésnek a Vissza gombot


def _signal_android_splash(cmd):
    """D-Bus jelzés a launchernek; igaz, ha sikerült."""
    if os.environ.get("PTH_TEST"):
        return False
    return pth_waybar_nav is not None and pth_waybar_nav._activate_launcher_action("android-splash", cmd) == 0


def exit_fullscreen(win, mark_suppressed=True):
    """Kilépés a teljes képernyőből (az ablak marad); `mark_suppressed=True` esetén
    az Android figyelő tudomásul veszi, hogy a felhasználó lépett ki, így az nem
    kapcsolja vissza magától."""
    aid = str((win or {}).get("app_id") or "").strip()
    is_android = is_android_app_id(aid)
    target = {"app_id": aid, "title": str((win or {}).get("title") or "")} if aid else win
    use_splash = (
        is_android
        and pth_android is not None
        and not os.environ.get("PTH_TEST")
    )
    if is_android and pth_android is not None and not os.environ.get("PTH_TEST"):
        pth_android.touch_runtime_state()
    cmd = "fs_exit"
    if pth_fs is not None and is_android:
        cur = pth_fs.read_state()
        if pth_fs.pth_bars.reflows_on_exit(cur):
            cmd = "fs_exit_bars"
        if mark_suppressed:
            pth_fs.write_state(pth_fs.note_manual_exit(cur))
        else:
            cur["auto"] = False
            cur["suppressed"] = False
            cur["manual"] = False
            pth_fs.write_state(cur)
    if use_splash and _signal_android_splash(cmd):
        return 0
    if not is_android and not os.environ.get("PTH_TEST") and pth_toplevels.ask_ui("unfull"):
        return 0            # a felület kicsinyíti vissza, mozgással
    ok = pth_toplevels.set_window_fullscreen(target, on=False)
    if ok and is_android and pth_android is not None and not os.environ.get("PTH_TEST"):
        pth_toplevels.activate_window(target)
    return 0 if ok else 1


def _log_ev(cat, ev, **data):
    if pth_event_log is not None:
        pth_event_log.log_event(cat, ev, "nav", **data)


def _hide_osk():
    _run_cmd(
        ["busctl", "--user", "call", "sm.puri.OSK0", "/sm/puri/OSK0", "sm.puri.OSK0", "SetVisible", "b", "false"],
        timeout=2.0,
    )


def close_own_osk():
    """Bezárja a saját (squeekboard) billentyűzetet, ha nyitva van. Az Android sajátjához nem nyúl."""
    if pth_waybar_nav is None or not pth_waybar_nav.read_osk_state()["open"]:
        return False
    try:
        import osk_proxy as pth_osk_proxy
        sent = pth_osk_proxy.send_osk_ctl("hide")
    except ImportError:
        sent = False
    if not sent:
        _hide_osk()
    return True


def _bar_tapped(source):
    """A sáv gombja csak koppintásra süljön el: húzásnál hamis (a felhúzásból a lisgd csinál Kezdőlapot)."""
    return source != "waybar" or pth_waybar_nav is None or pth_waybar_nav.pth_bar_touch.tapped()


def go_home(source="waybar", from_wh=False):
    """Ház gomb: a launcher takarórétege alatt zárja a billentyűzetet és rakja le az ablakokat."""
    if not _bar_tapped(source):
        return 0
    if source.startswith("gesture"):
        _log_ev("gesture", "swipe", dir=source, action="home")
    elif source != "bar":
        _log_ev("bar", "click", btn="home", source=source)
    if pth_waybar_nav is not None and not os.environ.get("PTH_TEST"):
        if pth_waybar_nav._activate_launcher_action("home") == 0:
            return 0
    # Tartalék út, ha a launcher nem válaszol:
    if not os.environ.get("PTH_TEST"):
        _hide_osk()
    if not from_wh and pth_toplevels is not None and not os.environ.get("PTH_TEST"):
        pth_toplevels.minimize_all_app_windows()
    return _run_cmd([WTYPE, "-M", "logo", "-k", "h", "-m", "logo"], timeout=2.0)


def minimize_active(source="titlebar"):
    """Aktuális ablak lerakása a központi navigációs vezérlőn keresztül (origin megőrzéssel)."""
    _log_ev("ui", "tap", btn="minimize", source=source)
    if pth_waybar_nav is not None and not os.environ.get("PTH_TEST"):
        if pth_waybar_nav._activate_launcher_action("nav-minimize") == 0:
            return 0
    if pth_toplevels is not None:
        w = pth_toplevels.active_window(pth_toplevels.list_windows())
        if w is not None:
            return 0 if pth_toplevels.minimize_window(w) else 1
    return 0


def close_active(source="titlebar"):
    """Aktuális ablak bezárása a központi navigációs vezérlőn keresztül (origin megőrzéssel)."""
    _log_ev("ui", "tap", btn="close", source=source)
    if pth_waybar_nav is not None and not os.environ.get("PTH_TEST"):
        if pth_waybar_nav._activate_launcher_action("nav-close") == 0:
            return 0
    if pth_toplevels is not None:
        w, _key = pth_toplevels.front_window(pth_toplevels.list_windows())
        if w is not None:
            aid = str(w.get("app_id") or "")
            if is_android_app_id(aid) and pth_android is not None:
                pkg = aid.split(".", 1)[1] if "." in aid else ""
                if pth_android.valid_package(pkg):
                    return 0 if pth_android.close_app(pkg) else 1
                return 0 if pth_android.close_active() else 1
            return 0 if pth_toplevels.close_window(w) else 1
    return 0


def edge_gesture(edge):
    """Alulról húzás: mindig a Kezdőlap (a launcher a teljes képernyőből is kilépteti az appot).
    Felülről húzás és az alsó szélre vitt egér (`mouse`): csak kilépés a teljes képernyőből."""
    if edge == "bottom":
        return go_home(source="gesture-bottom")
    if edge == "bar":
        # A sáv fölső csíkjáról indított felhúzás (osk_proxy): teljes képernyőn nincs sáv, ott az appé
        return 0 if active_fullscreen_window() is not None else go_home(source="gesture-bottom")
    _log_ev("gesture", "swipe", edge=edge)
    win = active_fullscreen_window()
    return exit_fullscreen(win) if win is not None else 0


def _android_window_visible():
    """Látszik-e Android-ablak: True / False, vagy None, ha az ablaklista nem kérdezhető le."""
    if any(is_android_app_id(w.get("app_id")) and not w.get("minimized") for w in pth_toplevels.list_windows()):
        return True
    # Az üres lista lekérdezési hiba is lehet
    return None if active_toplevel_ex()[0] == "error" else False


def _check_android_root_back(pkg_before):
    """Igaz, ha a Vissza után az Android-app BIZTOSAN kilépett vagy háttérbe ment.

    Bizonyíték: eltűnt az ablaka, az Android a saját kezdőképernyőjén áll, vagy egy másik nyitott
    app került elő. Ismeretlen állapotnál hamis: a Vissza az Androidé volt, marad az app."""
    if os.environ.get("PTH_TEST") or pth_android is None or pth_toplevels is None:
        return False
    before = str(pkg_before or "").strip().lower()
    open_pkgs = {p.lower() for p in pth_android.get_open_packages()}
    at_home = False
    for _ in range(ROOT_BACK_TRIES):
        time.sleep(ROOT_BACK_STEP_S)
        if _android_window_visible() is False:
            return True
        if at_home:
            continue        # az Android maga zárja be az ablakot, addig nem takarunk rá
        top = str(pth_android.top_android_package() or "").strip().lower()
        if top in _ANDROID_HOME_PKGS:
            at_home = True
        elif before and top != before and top in open_pkgs:
            return True
    return at_home


def go_back(from_keybind=False, wlrctl_bin=None, wtype_bin=None, root_helper=None, source="waybar"):
    """Kontextusfüggő Vissza művelet az aktív ablak alapján.

    Nyitott saját billentyűzet → csak az csukódik be, az app és az oldal marad;
    teljes képernyő → csak abból lép ki; szélről húzás Chromiumban → semmi, ott a böngésző lép;
    Android ablak → waydroid-back (a Kezdőlap csak akkor jön, ha az app biztosan kilépett);
    Launcher (vagy üres aktív lista, mert a Launcher skipTaskbar-os) → D-Bus nav-back
    (tartalék: Escape); más app → Alt+Left.
    """
    if not from_keybind and not _bar_tapped(source):
        return 0
    is_gesture = str(source).startswith("gesture")
    back_action = "nav-back-edge" if is_gesture else "nav-back"
    if is_gesture:
        _log_ev("gesture", "swipe", dir=source, action="back")
    elif source and source != "bar":            # a saját sáv maga naplózza
        _log_ev("bar", "click", btn="back", source=source)

    if close_own_osk():
        return 0
    if pth_waybar_nav is not None and not os.environ.get("PTH_TEST") and wlrctl_bin is None:
        try:
            lst = pth_waybar_nav.read_launcher_state()
            if lst.get("qs_open") or lst.get("panel_open") or lst.get("switcher_open"):
                if pth_waybar_nav._activate_launcher_action(back_action) == 0:
                    return 0
                if not lst.get("switcher_open") and pth_waybar_nav._activate_launcher_action("close-quick-settings") == 0:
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
        st_fs = pth_fs.read_state() if pth_fs is not None else {}
        if (is_android_app_id(fs_win.get("app_id")) and st_fs.get("manual")
                and (st_fs.get("android_fs") is True or st_fs.get("ime_top"))):
            # A gazda teljes képernyőjén az app maga is teljes képernyős (pl. videó), vagy nyitva van az Android
            # billentyűzete: a Vissza csak az appot lépteti, a gazdáé marad. A következő Vissza lép ki belőle.
            return _run_cmd(["sudo", "-n", root_helper or ROOT_HELPER, "waydroid-back"], timeout=WAYDROID_BACK_TIMEOUT_S)
        if (is_android_app_id(fs_win.get("app_id")) and pth_fs is not None
                and pth_fs.read_state().get("auto")):
            # Előbb a Back megy az appnak (mielőtt a restore_window_mode átméretezné az ablakot),
            # különben a YouTube eldobja az eseményt és teljes képernyős marad kis ablakban.
            rc = _run_cmd(["sudo", "-n", root_helper or ROOT_HELPER, "waydroid-back"],
                          timeout=WAYDROID_BACK_TIMEOUT_S)
            if not os.environ.get("PTH_TEST"):
                deadline = time.monotonic() + BACK_FS_WAIT_S
                while time.monotonic() < deadline:
                    st_now = pth_fs.read_state()
                    if st_now.get("android_fs") is False:
                        break
                    w_now = active_fullscreen_window()
                    if w_now is None:
                        return rc
                    time.sleep(0.04)
                st_now = pth_fs.read_state()
                w_now = active_fullscreen_window()
                if w_now is not None:
                    # Csak akkor jelöljük kézi kilépésnek, ha az app valóban teljes képernyős maradt
                    still_fs = st_now.get("android_fs") is True
                    exit_fullscreen(w_now, mark_suppressed=still_fs)
                return rc
            exit_fullscreen(fs_win, mark_suppressed=False)
            return rc
        return exit_fullscreen(fs_win, mark_suppressed=True)
    if is_gesture and pth_toplevels is not None and pth_toplevels.is_browser_app_id(app_id):
        return 0
    if is_android_app_id(app_id):
        pkg_before = ""
        if pth_android is not None and not os.environ.get("PTH_TEST") and wlrctl_bin is None:
            pkg_before = str((pth_android.get_runtime_state() or {}).get("package") or "").strip()
            if not pkg_before and str(app_id or "").lower().startswith("waydroid."):
                pkg_before = str(app_id).split(".", 1)[1].strip()
        rc = _run_cmd(["sudo", "-n", root_helper or ROOT_HELPER, "waydroid-back"],
                      timeout=WAYDROID_BACK_TIMEOUT_S)
        if rc == 0 and wlrctl_bin is None and not os.environ.get("PTH_TEST") and _check_android_root_back(pkg_before):
            app_key = f"android:{pkg_before}" if pkg_before else ""
            if pth_waybar_nav is not None:
                pth_waybar_nav._activate_launcher_action("nav-return-origin", str_param=app_key)
        return rc

    if from_keybind:
        time.sleep(0.15)
    wt = wtype_bin or WTYPE
    if st == "empty" or app_id == LAUNCHER_APP_ID:
        if pth_waybar_nav is not None and not os.environ.get("PTH_TEST") and wlrctl_bin is None and wtype_bin is None:
            if pth_waybar_nav._activate_launcher_action(back_action) == 0:
                return 0
        return _run_cmd([wt, "-k", "Escape"], timeout=2.0)
    return _run_cmd([wt, "-M", "alt", "-k", "Left", "-m", "alt"], timeout=2.0)


def _extract_source(args, default="waybar"):
    for idx, tok in enumerate(args):
        if tok == "--source" and idx + 1 < len(args):
            return args[idx + 1]
    return default


def _gesture_done(touch=True):
    """A képkeretet eltüntető első érintés kézmozdulatként se csináljon semmit, és az sem, amelyik megállva már előhozta
    az Appváltót. `touch`: ujj mozdulata, nem az egéré."""
    if pth_waybar_nav is None:
        return False
    if pth_waybar_nav.frame_swallows_touch():
        why = "photo-frame"
    elif touch and pth_waybar_nav.pth_bar_touch.gesture_spent():
        why = "spent"
    else:
        return False
    _log_ev("gesture", "swipe", edge=why)
    return True


def main(argv):
    if len(argv) >= 2 and argv[1] == "back":
        from_kb = "--from-keybind" in argv[2:]
        src = _extract_source(argv[2:], "keybind" if from_kb else "waybar")
        if src.startswith("gesture") and _gesture_done():
            return 0
        return go_back(from_keybind=from_kb, source=src)
    if len(argv) >= 2 and argv[1] == "home":
        src = _extract_source(argv[2:], "waybar")
        from_wh = "--from-wh" in argv[2:]
        return go_home(source=src, from_wh=from_wh)
    if len(argv) >= 2 and argv[1] == "minimize":
        src = _extract_source(argv[2:], "titlebar")
        return minimize_active(source=src)
    if len(argv) >= 2 and argv[1] == "close":
        src = _extract_source(argv[2:], "titlebar")
        return close_active(source=src)
    if len(argv) == 2 and argv[1] in ("edge-top", "edge-bottom", "edge-bar", "edge-mouse"):
        if _gesture_done(touch=argv[1] != "edge-mouse"):
            return 0
        return edge_gesture(argv[1].split("-", 1)[1])
    print("Használat: nav.py back [--from-keybind] [--source S] | home | minimize | close | edge-top | edge-bottom | edge-bar | edge-mouse", file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv))
