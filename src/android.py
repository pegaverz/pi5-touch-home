#!/usr/bin/env python3
"""Pi5 Touch Home – Android (Waydroid) munkamenet- és alkalmazáskezelő.

Ha az Android még nem fut, elindítja a Waydroid munkamenetet, megvárja amíg
valóban betölt (Session RUNNING + sys.boot_completed == 1), és csak utána
nyitja meg a kért alkalmazást. Nem importál GTK-t, így CLI-ből is gyors.
"""
import configparser
import contextlib
try:
    import fcntl
except ImportError:
    fcntl = None
import io
import itertools
import json
import os
try:
    import pwd
except ImportError:
    pwd = None
import re
import subprocess
import sys
import threading
import time

import event_log as pth_event_log
import nav as pth_nav
import settings as pth_settings

ANDROID_MARKER = "/var/lib/pi5-touch-home/android"
ANDROID_INIT_PENDING = os.environ.get("PTH_ANDROID_INIT_PENDING", "/var/lib/pi5-touch-home/android-init-pending")
ANDROID_INIT_STATUS = os.environ.get("PTH_ANDROID_INIT_STATUS", "/var/lib/pi5-touch-home/android-init.status")
ANDROID_DELETING = os.environ.get("PTH_ANDROID_DELETING", "/var/lib/pi5-touch-home/android-deleting")
ANDROID_DISABLED = os.environ.get("PTH_ANDROID_DISABLED", "/var/lib/pi5-touch-home/android-disabled")
WAYDROID_TUNED_MARKER = "/var/lib/pi5-touch-home/waydroid-tuned"
ROOT_HELPER = "/opt/pi5-touch-home/pi5-touch-home-root"
WAYDROID_CFG = os.environ.get("PTH_WAYDROID_CFG", "/var/lib/waydroid/waydroid.cfg")
WAYDROID_BASE_PROP = os.environ.get("PTH_WAYDROID_BASE_PROP", "/var/lib/waydroid/waydroid_base.prop")
IMAGE_DIRS = (
    "/var/lib/waydroid/images",
    "/etc/waydroid-extra/images",
    "/usr/share/waydroid-extra/images",
)
DEFAULT_TIMEOUT = 90
# A root android-tune minden lxc-attach hívása legfeljebb ~18 mp (timeout -k 3 15), összesen
# néhány ilyen hívás + a közös zárra várás; a Python oldal ennél tovább vár, hogy ne
# hagyjon félbe egy még dolgozó root folyamatot.
TUNE_TIMEOUT = 75
# Egy ablak- / app- / fagyasztás-művelet a root segédben: zárra várás (max. 25 mp) + néhány
# időkorlátos lxc hívás. A sudo-t nem öljük meg, amíg a root oldal még dolgozhat.
ROOT_LXC_TIMEOUT = 50
_LAST_CLOSE_TS = 0.0
_RECENT_CLOSE_RETRY_WINDOW_S = 4.0

# Bezárás és megnyitás versenye (a Kezdőlap folyamatán belül): mindig a később kért megnyitás nyer
_OPENS = itertools.count(1)
_OPENED = {"": 0}               # csomag -> a legutóbbi megnyitás sorszáma; "" = bármelyik app
_OPEN_LOCK = threading.Lock()
_CLOSE_LOCK = threading.Lock()
_LAUNCH_LOCK = threading.Lock()  # egyszerre egy bezárás: az alvó Androidot csak az első ébreszti
_closing_pkg = ""
WAKE_CLOSE_MAINT_S = 5.0        # bezárásért ébresztve a karbantartás várjon: a többi bezárás elől fogná a zárat
_STATE_LISTENERS = []
_STATE_LISTENERS_LOCK = threading.Lock()


def add_open_packages_listener(fn):
    """Feliratkozás a nyitott Android-csomagok változására (azonnali frissítéshez)."""
    if not callable(fn):
        return
    with _STATE_LISTENERS_LOCK:
        if fn not in _STATE_LISTENERS:
            _STATE_LISTENERS.append(fn)


def remove_open_packages_listener(fn):
    with _STATE_LISTENERS_LOCK:
        try:
            _STATE_LISTENERS.remove(fn)
        except ValueError:
            pass


def _notify_open_packages_changed():
    with _STATE_LISTENERS_LOCK:
        cbs = list(_STATE_LISTENERS)
    for fn in cbs:
        try:
            fn()
        except Exception as e:
            pth_event_log.log_event("android", "listener_err", "android", ok=False, err=str(e))

# Takarításnál letiltandó alapértelmezett rendszerappok (pm disable-user --user 0).
# A Play Áruház, Google Play szolgáltatások (gms, gsf), WebView, Beállítások és Fájlok megmarad.
DEFAULT_DISABLED_APPS = (
    ("com.google.android.googlequicksearchbox", "Google kereső"),
    ("com.google.android.apps.messaging", "Üzenetek"),
    ("com.google.android.dialer", "Telefon"),
    ("com.google.android.contacts", "Névjegyek"),
    ("org.lineageos.aperture", "Kamera"),
    ("org.lineageos.recorder", "Hangrögzítő"),
    ("org.lineageos.jelly", "LineageOS böngésző"),
    ("org.lineageos.eleven", "Zene"),
    ("org.lineageos.etar", "Naptár"),
    ("com.android.deskclock", "Óra"),
    ("com.android.calculator2", "Számológép"),
    ("com.android.gallery3d", "Galéria"),
    ("com.google.android.projection.gearhead", "Android Auto"),
    ("com.google.android.apps.turbo", "Eszköz-egészség"),
    ("com.google.android.as", "Android System Intelligence"),
    ("com.google.android.as.oss", "Private Compute Services"),
    ("com.google.android.tts", "Google Szövegfelolvasó"),
    ("com.google.android.feedback", "Google Visszajelzés"),
    ("com.google.android.apps.googlecamera.fishfood", "Google Kamera"),
    ("org.lineageos.waydroidupdater", "Waydroid Rendszerfrissítő"),
    ("com.stevesoltys.seedvault", "Seedvault mentés"),
    ("org.calyxos.backup.contacts", "Névjegy mentés"),
    ("com.android.printspooler", "Nyomtatási sor"),
    ("com.google.android.printservice.recommendation", "Nyomtatási ajánló"),
    ("com.android.bips", "Beépített nyomtatás"),
    ("com.android.dynsystem", "Dinamikus rendszerfrissítés"),
    ("com.android.dreams.basic", "Képernyővédő"),
    ("com.android.dreams.phototable", "Fotó képernyővédő"),
    ("com.android.wallpaper.livepicker", "Élő háttérképek"),
    ("com.android.egg", "Android Easter Egg"),
    ("com.android.emergency", "Vészhelyzeti adatok"),
    ("com.android.managedprovisioning", "Vállalati eszközkezelés"),
    ("com.google.android.gms.location.history", "Helyelőzmények"),
)
DEFAULT_DISABLED_MAP = dict(DEFAULT_DISABLED_APPS)
CORE_LAUNCHER_PACKAGES = (
    "com.android.vending",
    "com.android.settings",
)
HIDDEN_INTERNAL_PACKAGES = (
    "com.android.documentsui",
    "com.android.inputmethod.latin",
    "com.google.android.gms",
    "com.google.android.gsf",
    "org.lineageos.trebuchet",
    "com.android.launcher3",
)
KEPT_CORE_APPS = (
    ("com.android.vending", "Google Play Áruház"),
    ("com.google.android.gms", "Google Play szolgáltatások"),
    ("com.google.android.gsf", "Google Services Framework"),
    ("com.android.settings", "Android beállítások"),
    ("com.android.documentsui", "Fájlok"),
)


def display_name_for(pkg, raw_name=None):
    """Megjelenített appnév Android csomaghoz (a Beállítások ne keveredjen a launcherével)."""
    p = str(pkg or "").strip()
    if p == "com.android.settings":
        return "Android beállítások"
    return str(raw_name or p).strip() or p


def resolve_app_icon_path(pkg, home_dir=None):
    """Waydroid app valódi ikonfájljának feloldása (.desktop [Desktop Entry] Icon= vagy data/icons/*.png)."""
    p = str(pkg or "").strip()
    if not p or not valid_package(p):
        return None
    home = home_dir or _user_home()
    desktop_p = os.path.join(home, ".local/share/applications", f"waydroid.{p}.desktop")
    if os.path.isfile(desktop_p):
        try:
            with open(desktop_p, encoding="utf-8", errors="replace") as f:
                in_entry = False
                for ln in f:
                    s = ln.strip()
                    if s.startswith("["):
                        in_entry = (s == "[Desktop Entry]")
                        continue
                    if in_entry and s.startswith("Icon="):
                        ic = s.split("=", 1)[1].strip()
                        if ic and os.path.isfile(ic):
                            return ic
                        break
        except OSError:
            pass
    cand = os.path.join(home, ".local/share/waydroid/data/icons", f"{p}.png")
    if os.path.isfile(cand):
        return cand
    return None


def _run(cmd, timeout=10):
    try:
        r = subprocess.run(  # noqa: S603  # fix parancslista, nincs felhasználói bemenet
            cmd, capture_output=True, text=True, timeout=timeout,
            env=dict(os.environ, LC_ALL="C", LANG="C"),
        )
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def is_installed():
    """Igaz, ha a Waydroid képfájlok vagy a telepítési jelzőfájl megvan."""
    if os.path.isfile(ANDROID_MARKER):
        return True
    dirs = list(IMAGE_DIRS)
    try:
        with open(WAYDROID_CFG, encoding="utf-8", errors="replace") as f:
            for ln in f:
                m = re.match(r"^\s*images_path\s*=\s*(.+)$", ln)
                if m:
                    dirs.insert(0, m.group(1).strip())
    except OSError:
        pass
    for d in dirs:
        if d and os.path.isfile(os.path.join(d, "system.img")) and os.path.isfile(os.path.join(d, "vendor.img")):
            return True
    return False


def container_active():
    rc, out, _ = _run(["systemctl", "is-active", "waydroid-container.service"], 3)
    return rc == 0 and out.strip() == "active"


def _root_container_state():
    """A konténer állapota a root segédből (lxc-info, Binder/D-Bus nélkül, gyors):
    'RUNNING' | 'FROZEN' | 'STOPPED', vagy None, ha nem kérdezhető le."""
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return None
    rc, out, _ = _run(["sudo", "-n", ROOT_HELPER, "waydroid-state"], 8)
    st = out.strip().upper()
    if rc == 0 and st in ("RUNNING", "FROZEN", "STOPPED"):
        return st
    return None


def delete_state():
    """'none' | 'running' | 'interrupted' az android-deleting jelzőfájl és PID alapján."""
    p = os.environ.get("PTH_ANDROID_DELETING", ANDROID_DELETING)
    if not p or not os.path.isfile(p):
        return "none"
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            first = (f.readline() or "").strip()
    except OSError:
        return "interrupted"
    if first.isdigit():
        try:
            import android_setup as _as
            if _as.is_pid_alive(int(first), ("pi5-touch-home-root", "android_setup", "android-delete")):
                return "running"
            return "interrupted"
        except Exception:  # noqa: BLE001
            return "running"
    return "interrupted"


def is_deleting():
    """Igaz, ha az Android törlése éppen valóban fut."""
    return delete_state() == "running"


def is_delete_interrupted():
    """Igaz, ha egy korábbi Android-törlés félbeszakadt (pl. áramszünet)."""
    return delete_state() == "interrupted"


def is_initializing():
    """Igaz, ha az Android-előkészítés / letöltés még folyamatban van."""
    st = init_status_info() or {}
    if st.get("state") in ("waiting_net", "running", "stalled"):
        return True
    if st.get("state") in ("failed", "cancelled", "done", "deleting"):
        return False
    pending = os.environ.get("PTH_ANDROID_INIT_PENDING", ANDROID_INIT_PENDING)
    return bool(pending and os.path.isfile(pending))


def init_status_info():
    """Visszaadja az android-init.status JSON tartalmát (vagy None).
    Ha az állapotfájl futást jelez, de a PID már nem él, végleges hibává alakítja."""
    p = os.environ.get("PTH_ANDROID_INIT_STATUS", ANDROID_INIT_STATUS)
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            return None
        try:
            import android_setup as _as
            return _as.effective_status(d)
        except Exception:  # noqa: BLE001
            return d
    except (OSError, ValueError):
        return None


def has_partial_download():
    """Igaz, ha van félbemaradt letöltés vagy cache-fájl a Waydroid cache_http mappájában."""
    try:
        import android_setup as _as
        return _as.has_partial_download()
    except Exception:  # noqa: BLE001
        return False


def start_download(user=None, timeout=15):
    """Elindítja (vagy újraindítja) az Android letöltést a root segéden keresztül."""
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return False, "Teszt módban nem érhető el"
    cmd = ["sudo", "-n", ROOT_HELPER, "android-init-start"]
    if user:
        cmd.append(str(user))
    rc, _out, err = _run(cmd, timeout=timeout)
    return (rc == 0), (err.strip().splitlines()[-1] if err.strip() else "")


def cancel_download(timeout=15):
    """Megszakítja a futó Android letöltést a root segéden keresztül."""
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return False, "Teszt módban nem érhető el"
    rc, _out, err = _run(["sudo", "-n", ROOT_HELPER, "android-init-cancel"], timeout=timeout)
    return (rc == 0), (err.strip().splitlines()[-1] if err.strip() else "")


def estimate_delete_bytes(user=None, timeout=20):
    """Visszaadja a törléssel felszabadítható hely becslését bájtban."""
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return 0
    cmd = ["sudo", "-n", ROOT_HELPER, "android-delete-estimate"]
    if user:
        cmd.append(str(user))
    rc, out, _err = _run(cmd, timeout=timeout)
    if rc == 0:
        try:
            return max(0, int((out or "0").strip().splitlines()[-1]))
        except ValueError:
            pass
    return 0


def delete_android(user=None, timeout=90):
    """Biztonságos Android-törlés a root segéden keresztül. Visszaad: (ok, freed_bytes, err_msg)."""
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return False, 0, "Teszt módban nem érhető el"
    cmd = ["sudo", "-n", ROOT_HELPER, "android-delete"]
    if user:
        cmd.append(str(user))
    try:
        r = subprocess.run(  # noqa: S603  # fix parancslista
            cmd, capture_output=True, text=True, timeout=timeout,
            env=dict(os.environ, LC_ALL="C", LANG="C"),
        )
        rc, out, err = r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        if is_deleting():
            return False, 0, "A törlés a háttérben még fut…"
        return False, 0, "A törlés időkorlátja lejárt"
    except OSError as e:
        return False, 0, str(e)
    if rc == 0:
        try:
            freed = max(0, int((out or "0").strip().splitlines()[-1]))
        except ValueError:
            freed = 0
        return True, freed, ""
    lines = (err or out or "").strip().splitlines()
    return False, 0, (lines[-1] if lines else "Ismeretlen törlési hiba")


def is_first_boot(home_dir=None):
    """Igaz, ha az Android telepítve van, de még egyszer sem futott le az első felhasználói boot
    (még nincsenek Waydroid alkalmazás-ikonok a ~/.local/share/waydroid/data/icons mappában)."""
    if not is_installed():
        return False
    home = home_dir or _user_home()
    icons_dir = os.path.join(home, ".local/share/waydroid/data/icons")
    if not os.path.isdir(icons_dir):
        return True
    try:
        return not any(fn.endswith(".png") for fn in os.listdir(icons_dir))
    except OSError:
        return True


def ensure_core_desktops(home_dir=None, force=False):
    """Létrehozza az alapvető Android .desktop fájlokat (Google Play Áruház, Android beállítások),
    ha az Android telepítve van, de a Waydroid első munkamenete még nem generálta le őket.
    Így friss telepítés után azonnal látszanak az Összes app nézetben, és első kattintásra
    elindítják a Waydroidot (amely aztán feltölti a teljes app- és ikonlistát).
    Visszaadja a létrehozott fájlok számát."""
    if not force and not is_installed():
        return 0
    home = home_dir or _user_home()
    apps_dir = os.path.join(home, ".local/share/applications")
    try:
        os.makedirs(apps_dir, exist_ok=True)
    except OSError:
        return 0
    core_defs = (
        ("com.android.vending", "Google Play Áruház"),
        ("com.android.settings", "Android beállítások"),
    )
    created = 0
    for pkg, title in core_defs:
        dp = os.path.join(apps_dir, f"waydroid.{pkg}.desktop")
        icon_p = os.path.join(home, ".local/share/waydroid/data/icons", f"{pkg}.png")
        if os.path.exists(dp):
            # Ha egy korábbi stub még 'Icon=waydroid' értékkel maradt, de a valódi ikon már megvan, frissítsük.
            if os.path.isfile(icon_p):
                try:
                    with open(dp, encoding="utf-8", errors="replace") as f:
                        cur_txt = f.read()
                    if "X-Pi5TouchHome-CoreStub=true" in cur_txt and "\nIcon=waydroid\n" in f"\n{cur_txt}\n":
                        new_txt = re.sub(r"(?m)^Icon=waydroid\s*$", lambda _m, p=icon_p: f"Icon={p}", cur_txt)
                        if new_txt != cur_txt:
                            _atomic_write(dp, new_txt)
                            created += 1
                except OSError:
                    pass
            continue
        icon_val = icon_p if os.path.isfile(icon_p) else "waydroid"
        body = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={title}\n"
            f"Exec=waydroid app launch {pkg}\n"
            "Categories=X-WayDroid-App;\n"
            "X-Purism-FormFactor=Workstation;Mobile;\n"
            f"Icon={icon_val}\n"
            "NoDisplay=false\n"
            "X-Pi5TouchHome-CoreStub=true\n"
        )
        try:
            _atomic_write(dp, body)
            created += 1
        except OSError:
            pass
    return created


def is_package_installed(pkg, home_dir=None):
    """Igaz, ha a Waydroid csomag telepítve van (.desktop fájl vagy ikon alapján)."""
    p = str(pkg or "").strip()
    if not p or not valid_package(p):
        return False
    if p in CORE_LAUNCHER_PACKAGES:
        return is_installed()
    home = home_dir or _user_home()
    dp = os.path.join(home, ".local/share/applications", f"waydroid.{p}.desktop")
    if os.path.isfile(dp):
        return True
    ic = os.path.join(home, ".local/share/waydroid/data/icons", f"{p}.png")
    return os.path.isfile(ic)


def tile_availability(pkg, home_dir=None):
    """Android-csempe állapota: (state, subtitle).
    state: 'ready' | 'missing_app' | 'initializing' | 'not_installed'."""
    if delete_state() in ("running", "interrupted"):
        return "not_installed", "Nincs Android"
    if is_initializing():
        return "initializing", "Android készül…"
    if not is_installed():
        return "not_installed", "Nincs Android"
    if is_package_installed(pkg, home_dir=home_dir):
        return "ready", ""
    return "missing_app", "Nincs telepítve"


def open_play_store_page(pkg, timeout=DEFAULT_TIMEOUT):
    """Megnyitja a Play Áruház adott app-oldalát (szükség esetén elindítja az Androidot)."""
    p = str(pkg or "").strip()
    if not valid_package(p):
        return False, f"Érvénytelen csomagnév: {p}"
    if not is_installed():
        return False, "Nincs telepítve Android"
    ok, msg = start_session_and_wait(timeout=timeout)
    if not ok:
        return False, msg
    use_helper = (not os.environ.get("PTH_TEST")) and os.path.isfile(ROOT_HELPER)
    if use_helper:
        rc, _out, _err = _run(["sudo", "-n", ROOT_HELPER, "android-window", "intent", p], timeout=ROOT_LXC_TIMEOUT)
        if rc == 0:
            return True, "Play Áruház megnyitva"
    # Tartalék: sima Play Áruház indítás (nem írja felül a policy_control-t)
    return launch_app("com.android.vending", timeout=30)


def detailed_status():
    """'running' | 'frozen' | 'stopped' | 'initializing' | 'deleting' | 'not_installed' | 'unknown'.

    Elsődlegesen a root segéd waydroid-state (lxc-info) állapotát használja. A
    'waydroid status' csak tartalék; annak időtúllépése vagy hibája telepített
    rendszernél 'unknown' (nem 'not_installed'), csak az explicit „not initialized”
    szöveg jelent telepítetlen állapotot."""
    ds_st = delete_state()
    if ds_st == "running":
        return "deleting"
    if ds_st == "interrupted":
        return "delete_interrupted"
    if not is_installed():
        return "initializing" if is_initializing() else "not_installed"
    info = init_status_info() or {}
    if info.get("state") == "failed" and info.get("error_code") == "configure_failed" and not os.path.isfile(ANDROID_MARKER):
        return "configure_failed"
    if not container_active():
        return "stopped"
    st = _root_container_state()
    if st == "RUNNING":
        return "running"
    if st == "FROZEN":
        return "frozen"
    if st == "STOPPED":
        return "stopped"
    rc, out, err = _run(["waydroid", "status"], 6)
    txt = out + err
    if "not initialized" in txt.lower():
        return "not_installed"
    if rc != 0:
        return "unknown"
    if re.search(r"Container:\s*FROZEN", txt):
        return "frozen"
    if "RUNNING" in txt:
        return "running"
    return "stopped"


def status():
    """'running' | 'stopped' | 'not_installed' (a frozen is 'running'-nak számít)."""
    st = detailed_status()
    return "running" if st == "frozen" else st


def is_running():
    return status() == "running"


def is_boot_completed():
    """Igaz, ha az Android rendszer befejezte az indulást (sys.boot_completed == 1)."""
    rc, out, _ = _run(["waydroid", "prop", "get", "sys.boot_completed"], 4)
    return rc == 0 and out.strip() == "1"


def _is_real_netd_broken(rc, tok):
    """Csak valódi, nem üres, nem 'unknown' netd_broken válasz számít hibának."""
    if rc != 2 or not tok.startswith("netd_broken:"):
        return False
    state = tok.split(":", 1)[1].strip().lower()
    return bool(state) and state not in ("running", "unknown")


def check_network(timeout=12):
    """Csak olvasó, valódi IP + DNS ellenőrzés a futó Android konténerben (nem ébreszt).
    Visszaad: 'ok' | 'frozen' | 'stopped' | 'booting' | 'netd_broken' | 'no_ip' | 'no_ping' | 'no_dns' | 'query_failed' | 'timeout' | 'error'."""
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return "ok"
    rc, out, err = _run(["sudo", "-n", ROOT_HELPER, "waydroid-net-check"], timeout=timeout)
    val = (out or "").strip().splitlines()
    tok = val[-1].strip() if val else ""
    if rc == 0 and tok in ("ok", "frozen", "stopped"):
        return tok
    if _is_real_netd_broken(rc, tok):
        return "netd_broken"
    if tok in ("no_ip", "no_ping", "no_dns", "booting", "query_failed"):
        return tok
    if rc == 124 or "timed out" in (err or "").lower():
        return "timeout"
    return "error"


def heal_network(timeout=45):
    """Ellenőrzi a futó Android valódi hálózatát (netd + IP + DNS + host NAT/UFW), és szükség esetén
    javítja. Visszaad: 'ok' | 'frozen' | 'stopped' | 'booting' | 'netd_broken' | 'no_ip' | 'no_ping' | 'no_dns' | 'query_failed' | 'timeout' | 'error'."""
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return "ok"
    rc, out, err = _run(["sudo", "-n", ROOT_HELPER, "waydroid-net-heal"], timeout=timeout)
    tok = ((out or "").strip().splitlines() or [""])[-1].strip()
    if rc == 0:
        if tok in ("stopped", "frozen", "booting"):
            return tok
        if tok and tok != "ok":
            _log_net_heal(f"waydroid-net-heal: {tok}")
            pth_event_log.log_event("net", "android_net_heal", "android", result=tok)
        return "ok"
    if _is_real_netd_broken(rc, tok):
        _log_net_heal(f"waydroid-net-heal: {tok}")
        pth_event_log.log_event("net", "android_net_heal", "android", result="netd_broken")
        return "netd_broken"
    reason = tok or ("timeout" if (rc == 124 or "timed out" in (err or "").lower()) else "error")
    _log_net_heal(f"waydroid-net-heal hiba (rc={rc}): {reason}")
    pth_event_log.log_event("net", "android_net_heal", "android", result=reason, rc=rc)
    return reason


def parse_exit_info(raw):
    """Kivonja a legfrissebb kilépési okot és az utolsó am/frissítési sorokat a waydroid-exit-info kimenetből."""
    info = {}
    section = ""
    am_lines = []
    for ln in (raw or "").splitlines():
        s = ln.strip()
        if not s:
            continue
        if s.startswith("=== ") and s.endswith(" ==="):
            section = s[4:-4].strip()
            continue
        if section == "exit-info":
            for key in ("reason", "subreason", "status", "description", "timestamp"):
                tok = f"{key}="
                if tok in s and key not in info:
                    val = s.split(tok, 1)[1].strip()
                    if key in ("reason", "subreason", "status"):
                        val = val.split()[0].rstrip(",")
                    info[key] = val[:120]
        elif section == "am events":
            am_lines.append(s[:160])
        elif section == "package":
            for key in ("versionName", "lastUpdateTime"):
                tok = f"{key}="
                if tok in s and key not in info:
                    info[key] = s.split(tok, 1)[1].strip()[:60]
    if am_lines:
        info["am_last"] = am_lines[-1]
    return info


def log_vanished_diagnostics(pkg, timeout=6):
    """Háttérszálon naplózza az Android app váratlan eltűnésének okát (exit-info + am events)."""
    if not valid_package(pkg) or os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return {}
    rc, out, _ = _run(["sudo", "-n", ROOT_HELPER, "waydroid-exit-info", pkg], timeout=timeout)
    if rc != 0 or not (out or "").strip():
        return {}
    first = out.strip().splitlines()[0].strip()
    if first.startswith("container=") or first == "busy":
        pth_event_log.log_event("android", "app_vanished_diag", "android", pkg=pkg, state=first)
        return {"state": first}
    info = parse_exit_info(out)
    safe = {k: pth_event_log.sanitize_log_text(str(v)) for k, v in info.items()}
    pth_event_log.log_event("android", "app_vanished_diag", "android", pkg=pkg, **safe)
    return info


def sync_tune(user=None, timeout=TUNE_TIMEOUT):
    """Lefuttatja az egységes android-tune lépést a root segéden keresztül."""
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return True
    cmd = ["sudo", "-n", ROOT_HELPER, "android-tune"]
    if user:
        cmd.append(user)
    rc, _, _ = _run(cmd, timeout=timeout)
    return rc == 0


def freeze():
    """Lefagyasztja a futó Waydroid konténert (0% CPU)."""
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return False
    rc, _, _ = _run(["sudo", "-n", ROOT_HELPER, "waydroid-freeze"], timeout=ROOT_LXC_TIMEOUT)
    return rc == 0


def unfreeze():
    """Felébreszti a lefagyasztott Waydroid konténert."""
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return False
    rc, _, _ = _run(["sudo", "-n", ROOT_HELPER, "waydroid-unfreeze"], timeout=ROOT_LXC_TIMEOUT)
    return rc == 0


def playback_state():
    """Folyik-e lejátszás a futó Androidban: "playing" | "idle" | "unknown" (nem felelt)."""
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return "idle"
    rc, out, _ = _run(["sudo", "-n", ROOT_HELPER, "waydroid-playing"], timeout=25)
    st = out.strip()
    return st if rc == 0 and st in ("playing", "idle") else "unknown"


def is_playing():
    """Igaz, ha Androidban jelenleg zene vagy videó lejátszás folyik."""
    return playback_state() == "playing"


def _user_home():
    env_home = os.environ.get("PTH_USER_HOME")
    if env_home:
        return os.path.expanduser(env_home)
    su = os.environ.get("SUDO_USER")
    if su and su != "root" and pwd is not None:
        try:
            return pwd.getpwnam(su).pw_dir
        except KeyError:
            pass
    return os.path.expanduser("~")


def density_for_window(width, height):
    """Legnagyobb egész DPI (>= 120), amivel a rövidebb oldal >= 600 dp (tablet mód)."""
    shorter = min(int(width), int(height))
    if shorter <= 0:
        return 175
    return max(120, (shorter * 160) // 601)


def titlebar_height(home_dir=None):
    """A Waydroid ablak felső sávjának magassága px-ben (themerc-override vagy képlet)."""
    home = home_dir or _user_home()
    theme_p = os.path.join(home, ".config/pi5-touch-home/labwc/themerc-override")
    try:
        with open(theme_p, encoding="utf-8", errors="replace") as f:
            txt = f.read()
        m_bh = re.search(r"^window\.button\.height:\s*(\d+)", txt, flags=re.M)
        m_ph = re.search(r"^window\.titlebar\.padding\.height:\s*(\d+)", txt, flags=re.M)
        if m_bh and m_ph:
            return int(m_bh.group(1)) + 2 * int(m_ph.group(1))
    except OSError:
        pass
    # Tartalék (nincs még generált téma): a dizájnrendszer 44 dp-s fejléce, padding nélkül
    w, _h, _dock_h, factor = _display_base(home)
    s = round(w / 1920.0 * factor, 4)
    return max(44, int(44 * s * 1.5 + 0.5))


def _display_base(home_dir=None):
    home = home_dir or _user_home()
    cfg_dir = os.path.join(home, ".config/pi5-touch-home")
    w, h, factor = 1280, 720, 1.0
    try:
        with open(os.path.join(cfg_dir, "display.json"), encoding="utf-8") as f:
            dj = json.load(f)
        mode = str(dj.get("mode") or "")
        if "x" in mode:
            mw, mh = (int(x) for x in mode.split("x", 1))
            if mw > 0 and mh > 0:
                w, h = mw, mh
        if isinstance(dj.get("scale_factor"), (int, float)) and dj["scale_factor"] > 0:
            factor = pth_settings.snap_size(dj["scale_factor"])
    except (OSError, ValueError):
        pass
    try:
        trial_p = os.path.join(home, ".cache/pi5-touch-home/display-trial.json")
        with open(trial_p, encoding="utf-8") as f:
            tmode = str(json.load(f).get("new") or "")
        if "x" in tmode:
            mw, mh = (int(x) for x in tmode.split("x", 1))
            if mw > 0 and mh > 0:
                w, h = mw, mh
    except (OSError, ValueError):
        pass

    dock_h = None
    try:
        with open(os.path.join(cfg_dir, "waybar/config.jsonc"), encoding="utf-8") as f:
            wb = json.load(f)
        if isinstance(wb.get("height"), int) and wb["height"] > 0:
            dock_h = wb["height"]
    except (OSError, ValueError):
        pass
    if dock_h is None:
        dock_h = max(1, round(pth_settings.DEFAULT_DOCK_H * (w / 1920.0) * factor))
    return w, h, dock_h, factor


def window_dimensions(home_dir=None):
    """Visszaadja az aktuális képernyő- és dokkméretet: (képernyő_sz, képernyő_m, dokk_m)."""
    w, h, dock_h, _factor = _display_base(home_dir)
    return w, h, dock_h


def fixed_display_size(home_dir=None, prop_path=None):
    """A futó Android rögzített kijelzőmérete, egyben az ablakának mérete: (szélesség, magasság).

    A `waydroid_base.prop` a mérvadó: felbontás-próba alatt és a „Megtartom” utáni háttér-
    újraindításig a képernyő már az új módban van, az Android viszont még a régi méretű.
    """
    w = h = 0
    try:
        with open(prop_path or WAYDROID_BASE_PROP, encoding="utf-8", errors="replace") as f:
            for ln in f:
                key, _, val = ln.strip().partition("=")
                if key == "persist.waydroid.width" and val.strip().isdigit():
                    w = int(val)
                elif key == "persist.waydroid.height" and val.strip().isdigit():
                    h = int(val)
    except OSError:
        pass
    if w > 0 and h > 0:
        return w, h
    sw, sh, _dock_h = window_dimensions(home_dir)
    return int(sw), int(sh)


def client_dimensions(home_dir=None):
    """Visszaadja az Android kliens területét: (szélesség, kliens_magasság, dokk_m, sáv_m)."""
    w, h, dock_h = window_dimensions(home_dir)
    bar_h = titlebar_height(home_dir)
    usable_h = max(200, int(h) - int(dock_h))
    client_h = max(200, usable_h - int(bar_h))
    return int(w), int(client_h), int(dock_h), int(bar_h)


def display_bars_px(home_dir=None):
    """A mi felső fejlécünk és alsó dokkunk magassága px-ben: (bar_h, dock_h)."""
    _w, _h, dock_h = window_dimensions(home_dir)
    bar_h = titlebar_height(home_dir)
    return int(bar_h), int(dock_h)


def normal_density(width, height):
    """Az Android DPI-je Normál méretnél, adott felbontáson (720p: 165, 1080p: 247)."""
    s = width / 1920.0
    dock_h = max(1, round(pth_settings.DEFAULT_DOCK_H * s))
    bar_h = max(44, int(44 * s * 1.5 + 0.5))
    return density_for_window(width, max(200, int(height) - dock_h - bar_h))


def recommended_density(home_dir=None):
    """Az ajánlott Android DPI: a Normál méreté, minden fokozatnál. A táblagépes elrendezés a
    teljes kijelzőből számolódik (sw698dp), a magasabb sávjaink nem veszélyeztetik."""
    w, h, _dock_h = window_dimensions(home_dir)
    return normal_density(w, h)


def recommended_font_scale(home_dir=None):
    """Az Android betűmérete: a felület fokozata (a DPI nem változik vele)."""
    return _display_base(home_dir)[3]


def _settings_file(settings_path=None, home_dir=None):
    home = home_dir or _user_home()
    return settings_path or os.environ.get("PTH_SETTINGS") or os.path.join(
        home, ".config/pi5-touch-home/settings.json"
    )


def mode_dimensions(mode="landscape", home_dir=None):
    """Visszaadja (szélesség, magasság) párban a fix Android-ablak kliensméretét."""
    w, client_h, _dock_h, _bar_h = client_dimensions(home_dir)
    return int(w), client_h


def app_window_geometry(pkg=None, settings_path=None, home_dir=None):
    """Visszaadja az app Android/Wayland kliens méretét: ('landscape', width, height)."""
    cw, ch = mode_dimensions("landscape", home_dir=home_dir)
    return "landscape", cw, ch


def _runtime_state_path(home_dir=None):
    env_p = os.environ.get("PTH_ANDROID_STATE")
    if env_p:
        return env_p
    home = home_dir or _user_home()
    return os.path.join(home, ".cache/pi5-touch-home/android-window.json")


def get_runtime_state(home_dir=None):
    p = _runtime_state_path(home_dir)
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            return d
    except (OSError, ValueError):
        pass
    return {}


def _atomic_write(path, text, mode=None):
    """Közös atomi fájlírás (settings.atomic_write)."""
    pth_settings.atomic_write(path, text, mode=mode)


_RUNTIME_LOCK_TIMEOUT_S = 0.5


@contextlib.contextmanager
def _runtime_state_lock(home_dir=None, timeout_s=_RUNTIME_LOCK_TIMEOUT_S):
    """Folyamatközi kizárólagos zár az android-window.json RMW műveleteihez.

    FONTOS: nem rekurzív – csak a külső publikus függvények vegyék fel, belül
    kizárólag a zár nélküli `_..._unlocked` segédfüggvények hívhatók.
    Korlátos várakozás után (0,5 mp) naplóz és továbbmegy, sudo alatt nem tartjuk.
    """
    if fcntl is None:
        yield
        return
    lp = _runtime_state_path(home_dir) + ".lock"
    fd = None
    locked = False
    try:
        os.makedirs(os.path.dirname(lp), exist_ok=True)
        fd = os.open(lp, os.O_CREAT | os.O_RDWR, 0o600)
        deadline = time.monotonic() + float(timeout_s)
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except (BlockingIOError, OSError) as e:
                if getattr(e, "errno", None) not in (11, 35, None) and not isinstance(e, BlockingIOError):
                    break
                if time.monotonic() >= deadline:
                    pth_event_log.log_event(
                        "android", "state_lock_timeout", "android", ok=False, path=lp,
                    )
                    break
                time.sleep(0.01)
    except OSError:
        pass
    try:
        yield
    finally:
        if fd is not None:
            if locked:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
            try:
                os.close(fd)
            except OSError:
                pass


def _set_runtime_state_unlocked(pkg, mode, width=None, height=None, home_dir=None, open_packages=None):
    p = _runtime_state_path(home_dir)
    norm_mode = str(mode or "landscape")
    if norm_mode not in ("landscape", "portrait"):
        norm_mode = "landscape"
    prev = get_runtime_state(home_dir)
    data = {"package": str(pkg or ""), "mode": norm_mode}
    if open_packages is None:
        pkgs = prev.get("open_packages")
        if isinstance(pkgs, list):
            data["open_packages"] = [str(x) for x in pkgs if valid_package(x)]
    else:
        data["open_packages"] = [str(x) for x in open_packages if valid_package(x)]
    if width and height:
        try:
            data["width"] = int(width)
            data["height"] = int(height)
        except (TypeError, ValueError):
            pass
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        _atomic_write(p, json.dumps(data))
    except OSError:
        pass


def set_runtime_state(pkg, mode, width=None, height=None, home_dir=None, open_packages=None):
    with _runtime_state_lock(home_dir):
        _set_runtime_state_unlocked(
            pkg, mode, width=width, height=height, home_dir=home_dir, open_packages=open_packages,
        )
    _notify_open_packages_changed()


def parse_running_state(rt):
    """Egységes futó Android-állapot: `(active_pkg, open_packages)`.

    `open_packages` mindig lista: üres lista esetén egyetlen Android-app sem számít futónak
    (a hátramaradt Waydroid Wayland-felület halott vagy épp bezáródó szellemablak).
    """
    st = rt if isinstance(rt, dict) else {}
    cur = str(st.get("package") or "").strip()
    raw = st.get("open_packages")
    pkgs = []
    if isinstance(raw, list):
        for p in raw:
            ps = str(p or "").strip()
            if valid_package(ps) and ps not in pkgs:
                pkgs.append(ps)
    elif valid_package(cur):
        pkgs.append(cur)
    active = cur if (valid_package(cur) and cur in pkgs) else (pkgs[0] if pkgs else "")
    return active, pkgs


def read_running_state(home_dir=None):
    """A futó Android-appok egységes állapota: `(active_pkg, open_packages)`."""
    return parse_running_state(get_runtime_state(home_dir))


def _get_open_packages_unlocked(home_dir=None):
    st = get_runtime_state(home_dir)
    raw = st.get("open_packages")
    pkgs = []
    if isinstance(raw, list):
        for p in raw:
            ps = str(p or "").strip()
            if valid_package(ps) and ps not in pkgs:
                pkgs.append(ps)
    cur = str(st.get("package") or "").strip()
    if valid_package(cur) and cur not in pkgs:
        pkgs.insert(0, cur)
    return pkgs


def get_open_packages(home_dir=None):
    """Fix módban a jelenleg nyitott (előtérben + háttérben élő) Android csomagok listája."""
    return _get_open_packages_unlocked(home_dir)


def record_open_package(pkg, home_dir=None):
    """Felveszi / előrehozza a csomagot a nyitott Android appok listájában."""
    pkg = str(pkg or "").strip()
    if not valid_package(pkg):
        return []
    with _runtime_state_lock(home_dir):
        pkgs = [p for p in _get_open_packages_unlocked(home_dir) if p != pkg]
        pkgs.insert(0, pkg)
        _set_runtime_state_unlocked(pkg, "landscape", home_dir=home_dir, open_packages=pkgs)
    _notify_open_packages_changed()
    return pkgs


def _restore_open_package(pkg, home_dir=None, as_front=False):
    """Sikertelen bezárás után visszateszi a csomagot a nyitottak közé (más app elé nem ugrik)."""
    pkg = str(pkg or "").strip()
    if not valid_package(pkg):
        return []
    with _runtime_state_lock(home_dir):
        pkgs = [p for p in _get_open_packages_unlocked(home_dir) if p != pkg]
        if as_front or not pkgs:
            pkgs.insert(0, pkg)
        else:
            pkgs.append(pkg)
        _set_runtime_state_unlocked(pkgs[0], "landscape", home_dir=home_dir, open_packages=pkgs)
    _notify_open_packages_changed()
    return pkgs


def remove_open_package(pkg, home_dir=None):
    """Eltávolítja a csomagot a nyitott Android appok listájából, visszaadja a maradékot."""
    pkg = str(pkg or "").strip()
    with _runtime_state_lock(home_dir):
        pkgs = [p for p in _get_open_packages_unlocked(home_dir) if p != pkg]
        if pkgs:
            _set_runtime_state_unlocked(pkgs[0], "landscape", home_dir=home_dir, open_packages=pkgs)
        else:
            _clear_runtime_state_unlocked(home_dir)
    _notify_open_packages_changed()
    return pkgs


def expected_dimensions(mode=None, home_dir=None, settings_path=None):
    """Visszaadja (szélesség, magasság, False) hármast a fix kijelzőméretű Android-ablakhoz."""
    w, h, _dock_h = window_dimensions(home_dir)
    return int(w), int(h), False


def _clear_runtime_state_unlocked(home_dir=None):
    try:
        os.remove(_runtime_state_path(home_dir))
    except OSError:
        pass


def clear_runtime_state(home_dir=None):
    with _runtime_state_lock(home_dir):
        _clear_runtime_state_unlocked(home_dir)
    _notify_open_packages_changed()


def touch_runtime_state(home_dir=None):
    """Frissíti az állapotfájl időbélyegét átmenet előtt (grace-ablak a fswatch számára)."""
    p = _runtime_state_path(home_dir)
    try:
        if os.path.exists(p):
            os.utime(p, None)
    except OSError:
        pass


# Android csomagnév – közös szabály a settings.py-ból
PKG_RE = pth_settings.PKG_RE


def valid_package(pkg):
    return pth_settings.valid_package(str(pkg or "").strip())


def _valid_pkg(pkg):
    """Csomagnév, vagy a „Waydroid” álnév (a teljes Android-ablak, csak ablakműveletekhez)."""
    return str(pkg or "").strip() == "Waydroid" or valid_package(pkg)


def _labwc_keys_safe(wait_s=0.0, active_fn=None, windows_fn=None):
    """Igaz, ha a Super+Alt+… ablakparancs biztonságosan elküldhető wtype-pal: van Waydroid
    ablak, és az aktív ablak Waydroid vagy a Launcher (üres aktív lista = skipTaskbar-os
    Launcher). Idegen app (pl. Chromium) vagy wlrctl-hiba esetén nem – a billentyűk oda
    kerülhetnének. wait_s ideig újranéz (egy épp kiadott fókuszváltás beérésére)."""
    active_fn = active_fn or pth_nav.active_toplevel_ex
    windows_fn = windows_fn or waydroid_window_ids
    if not windows_fn():
        return False
    deadline = time.monotonic() + max(0.0, float(wait_s))
    while True:
        st, aid, _ = active_fn()
        if st == "empty" or (st == "ok" and (aid == pth_nav.LAUNCHER_APP_ID or pth_nav.is_android_app_id(aid))):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def get_live_top_package(timeout=1.5):
    """Lekérdezi a valódi Android-oldali legfelső (fókuszált) csomagnevet, nem cache-ből."""
    if os.environ.get("PTH_TEST"):
        return ""
    if not os.path.isfile(ROOT_HELPER):
        return ""
    rc, out, _ = _run(["sudo", "-n", ROOT_HELPER, "android-window", "top"], timeout=timeout)
    if rc != 0 or not out:
        return ""
    pkg = out.strip().splitlines()[-1].strip()
    return pkg if valid_package(pkg) else ""


def resolve_front_android_window(wins=None, prefer_app_id=None, query_top=True):
    """Feloldja a valóban elöl lévő Android-ablakot friss Wayland-listából és Android top-ból.

    Visszaadja: {"app_id": str, "title": str, "package": str, "fullscreen": bool} vagy None.
    """
    try:
        import toplevels as pth_toplevels
    except Exception:
        return None
    if wins is None:
        wins = pth_toplevels.list_windows()
    vis = [
        w for w in (wins or ())
        if pth_toplevels.is_android_app_id(w.get("app_id")) and not w.get("minimized")
    ]
    if not vis:
        return None

    chosen = None
    pref = str(prefer_app_id or "").strip().lower()
    active_vis = [w for w in vis if w.get("active")]

    if len(vis) == 1:
        chosen = vis[0]
    else:
        top_pkg = get_live_top_package(timeout=1.2) if query_top else ""
        if top_pkg:
            want_aid = f"waydroid.{top_pkg}".lower()
            chosen = next((w for w in vis if str(w.get("app_id") or "").strip().lower() == want_aid), None)
        if chosen is None and active_vis:
            chosen = active_vis[0]
        if chosen is None and pref:
            chosen = next((w for w in vis if str(w.get("app_id") or "").strip().lower() == pref), None)
        if chosen is None:
            chosen = vis[0]

    aid = str(chosen.get("app_id") or "").strip()
    pkg = aid.split(".", 1)[1].strip() if aid.lower().startswith("waydroid.") else ""
    if not valid_package(pkg):
        pkg = get_live_top_package(timeout=1.2) if query_top else ""
    return {
        "app_id": aid,
        "title": str(chosen.get("title") or "").strip(),
        "package": pkg,
        "fullscreen": bool(chosen.get("fullscreen")),
    }


def is_app_drawn(pkg, timeout=2.0):
    """Igaz, ha a kért Android-app valódi (nem Splash/Starting) ablaka elöl van és HAS_DRAWN."""
    p = str(pkg or "").strip()
    if not valid_package(p):
        return True
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return True
    rc, out, _ = _run(["sudo", "-n", ROOT_HELPER, "waydroid-drawn", p], timeout=timeout)
    return rc == 0 and (out or "").strip() == "drawn"


_LOGCAT_TS_RE = re.compile(r"^(\d{2})-(\d{2})\s+(\d{2}):(\d{2}):(\d{2})(?:\.\d+)?\b")


def _parse_logcat_line_epoch(line, now_epoch=None):
    m = _LOGCAT_TS_RE.match(str(line or "").strip())
    if not m:
        return None
    now = time.time() if now_epoch is None else float(now_epoch)
    lt = time.localtime(now)
    mon, day, hr, mn, sec = (int(x) for x in m.groups())
    year = lt.tm_year
    if mon == 12 and lt.tm_mon == 1:
        year -= 1
    elif mon == 1 and lt.tm_mon == 12:
        year += 1
    try:
        return time.mktime((year, mon, day, hr, mn, sec, 0, 0, -1))
    except (OverflowError, ValueError):
        return None


def parse_recent_crash_for_pkg(logcat_text, pkg, since_epoch=None, now_epoch=None):
    """Igaz, ha a waydroid-crashes kimenetben friss összeomlás vagy ANR szerepel a csomagra."""
    want = str(pkg or "").strip().lower()
    if not want or not logcat_text:
        return False
    lines = str(logcat_text).splitlines()
    cutoff = (float(since_epoch) - 2.0) if since_epoch is not None else None
    recent_fatal_ts = None
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        ts = _parse_logcat_line_epoch(s, now_epoch=now_epoch)
        if cutoff is not None and ts is not None and ts < cutoff:
            continue
        low = s.lower()
        if "fatal exception" in low:
            recent_fatal_ts = ts if ts is not None else 0.0
            continue
        if recent_fatal_ts is not None and "process:" in low and want in low:
            return True
        if want in low and (
            f"anr in {want}" in low
            or f"process {want} has died" in low
            or f"process: {want}," in low
            or f"process: {want} " in low
            or low.endswith(f"process: {want}")
        ):
            return True
    return False


def check_recent_crash(pkg, since_epoch=None, timeout=2.5):
    """Lekérdezi a waydroid-crashes kimenetet, és jelzi, ha a csomag frissen összeomlott."""
    p = str(pkg or "").strip()
    if not valid_package(p) or os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return False
    if _fast_container_state() != "running":
        return False
    rc, out, _ = _run(["sudo", "-n", ROOT_HELPER, "waydroid-crashes"], timeout=timeout)
    if rc != 0 or not out:
        return False
    return parse_recent_crash_for_pkg(out, p, since_epoch=since_epoch)


def wait_app_visual_ready(
    pkg,
    want_size=None,
    *,
    require_fullscreen=False,
    timeout_s=35.0,
    settle_ms=100,
    check_drawn=True,
    drawn_fallback_s=5.0,
    slow_notify_s=6.5,
    on_slow=None,
    since_epoch=None,
    cancel_ev=None,
    drawn_check_interval_s=0.25,
):
    """Megvárja, amíg a Waydroid ablak végleges méretben van ÉS az app kirajzolta a tartalmát.

    Lassú indulásnál nem szakad meg korán; csak valódi hiba (leállt Waydroid, app-összeomlás)
    vagy a hosszú biztonsági időkorlát esetén tér vissza hibával.
    `require_fullscreen=None`: az ablak teljes képernyős állapota mindegy (a mérete ugyanaz).
    Visszaadja: (ready_bool, reason_str):
      'drawn' | 'size_ready' | 'fallback' | 'cancelled' | 'waydroid_stopped' | 'app_crashed' | 'timeout'
    """
    if os.environ.get("PTH_TEST") or not os.environ.get("WAYLAND_DISPLAY"):
        return True, "drawn"
    try:
        import toplevels as pth_toplevels
    except Exception:
        return True, "size_ready"

    if want_size is None:
        want_size = fixed_display_size()
    want_w, want_h = int(want_size[0]), int(want_size[1])
    want_pkg_aid = f"waydroid.{pkg}".lower() if valid_package(pkg) else ""

    t_start = time.monotonic()
    deadline = t_start + max(0.2, float(timeout_s))
    size_ok_since = None
    saw_no_proto = 0
    slow_notified = False
    last_health_check = t_start
    last_drawn_check = None
    drawn_interval = max(0.05, float(drawn_check_interval_s))

    # Tartós Wayland toplevel-kapcsolat a ciklus idejére (ha nem mockolt a list_windows)
    list_fn = pth_toplevels.list_windows
    use_persistent_wl = (
        not os.environ.get("PTH_TEST_TOPLEVELS")
        and getattr(list_fn, "__module__", "") == getattr(pth_toplevels, "__name__", "")
        and getattr(list_fn, "__name__", "") == "list_windows"
        and hasattr(pth_toplevels, "WaylandToplevelClient")
    )
    wl_cli = None
    if use_persistent_wl:
        try:
            c = pth_toplevels.WaylandToplevelClient()
            c.connect(timeout=0.5)
            wl_cli = c
        except OSError:
            try:
                c.close_conn()
            except Exception:  # noqa: S110  # sikertelen Wayland kliens takarítása
                pass
            wl_cli = None

    try:
        while True:
            if cancel_ev is not None and cancel_ev.is_set():
                return False, "cancelled"

            if wl_cli is not None:
                try:
                    wl_cli.pump_nonblocking()
                    wins = wl_cli.snapshot()
                except OSError:
                    try:
                        wl_cli.close_conn()
                    except Exception:  # noqa: S110  # hibás Wayland socket bezárása
                        pass
                    wl_cli = None
                    wins = pth_toplevels.list_windows()
            else:
                wins = pth_toplevels.list_windows()
            wd_vis = [
                w for w in wins
                if pth_toplevels.is_android_app_id(w.get("app_id"))
                and not w.get("minimized")
                and (require_fullscreen is None
                     or bool(w.get("fullscreen")) == bool(require_fullscreen))
            ]
            # Ha több Waydroid ablak van és ismert a csomag, a célcsomag ablaka legyen elöl/aktív
            target_vis = None
            if wd_vis:
                if want_pkg_aid:
                    target_vis = next(
                        (w for w in wd_vis if str(w.get("app_id") or "").strip().lower() == want_pkg_aid),
                        None,
                    )
                if target_vis is None:
                    target_vis = next((w for w in wd_vis if w.get("active")), wd_vis[0])

            size_ok = False
            if target_vis is not None:
                aid = target_vis.get("app_id")
                sz = pth_toplevels.query_toplevel_size(app_id=aid, timeout=0.25)
                if sz is None:
                    sz = pth_toplevels.query_toplevel_size(app_id_prefix="waydroid", timeout=0.25)
                if sz is None:
                    saw_no_proto += 1
                    if saw_no_proto >= 4:
                        size_ok = True
                elif abs(sz[0] - want_w) <= 4 and abs(sz[1] - want_h) <= 4:
                    size_ok = True

            now = time.monotonic()
            if size_ok:
                if size_ok_since is None:
                    size_ok_since = now
                if (not check_drawn) or (not valid_package(pkg)):
                    drawn_ok = True
                elif last_drawn_check is None or (now - last_drawn_check) >= drawn_interval:
                    last_drawn_check = now
                    drawn_ok = is_app_drawn(pkg, timeout=1.5)
                else:
                    drawn_ok = False
                if drawn_ok:
                    reason = "drawn" if check_drawn else "size_ready"
                    if settle_ms > 0:
                        end_settle = time.monotonic() + (settle_ms / 1000.0)
                        while time.monotonic() < end_settle:
                            if cancel_ev is not None and cancel_ev.is_set():
                                return False, "cancelled"
                            time.sleep(0.02)
                    return True, reason
                if drawn_fallback_s > 0 and (now - size_ok_since) >= drawn_fallback_s:
                    return True, "fallback"
            else:
                size_ok_since = None

            if not slow_notified and slow_notify_s > 0 and (now - t_start) >= float(slow_notify_s):
                slow_notified = True
                if callable(on_slow):
                    try:
                        on_slow()
                    except Exception as e:
                        pth_event_log.log_event("android", "on_slow_err", "android", ok=False, err=str(e))

            if now - last_health_check >= 2.0:
                last_health_check = now
                if _fast_container_state() == "stopped":
                    return False, "waydroid_stopped"
                if since_epoch is not None and (now - t_start) >= 2.0 and check_recent_crash(pkg, since_epoch=since_epoch):
                    return False, "app_crashed"

            if now >= deadline:
                if check_drawn and valid_package(pkg) and is_app_drawn(pkg, timeout=1.2):
                    return True, "drawn"
                return False, "timeout"
            time.sleep(0.05)
    finally:
        if wl_cli is not None:
            try:
                wl_cli.close_conn()
            except Exception:  # noqa: S110  # kilépési Wayland kliens takarítás
                pass


def prepare_fullscreen_geometry(wait_s=0.4, app_id=None):
    """Fix kijelzőméretű Android mellett nincs átméretezés – csak állapotjelzés."""
    del wait_s, app_id
    touch_runtime_state()
    return True


def ensure_fixed_window_size(want_w, want_h, app_id=None, wait_s=1.5, retry_after_s=0.35):
    """Fix kijelzőméretű Android mellett nem méretez át: csak ellenőrzi az ablak meglétét."""
    del want_w, want_h, app_id, wait_s, retry_after_s
    return True


def restore_window_mode(home_dir=None, app_id=None):
    """Fix kijelzőméretű Android mellett nem méretez át: csak fókuszálja az ablakot, ha adott."""
    del home_dir
    if os.environ.get("PTH_TEST") or not os.environ.get("WAYLAND_DISPLAY"):
        return True
    aid = str(app_id or "").strip()
    if aid:
        try:
            import toplevels as pth_toplevels
            pth_toplevels.activate_window({"app_id": aid})
        except Exception as e:
            pth_event_log.log_event("android", "activate_err", "android", ok=False, err=str(e))
    return True


def waydroid_window_ids():
    """Visszaadja az összes nyitott Waydroid ablak app_id-jét."""
    if os.environ.get("PTH_TEST") or not os.environ.get("WAYLAND_DISPLAY"):
        return []
    rc, out, _ = _run(["wlrctl", "toplevel", "list"], 2)
    if rc != 0 or not out:
        return []
    ids = [ln.split(":", 1)[0].strip() for ln in out.splitlines() if ln.strip()]
    return [aid for aid in ids if aid.lower() == "waydroid" or aid.lower().startswith("waydroid.")]


def active_android_package(home_dir=None):
    """Visszaadja az éppen futó előtérbeli Android csomagnevet, ha van."""
    if not os.environ.get("PTH_TEST") and os.path.isfile(ROOT_HELPER) and detailed_status() == "running":
        rc, out, _ = _run(["sudo", "-n", ROOT_HELPER, "android-window", "active"], timeout=25)
        pkg = out.strip()
        if rc == 0 and _valid_pkg(pkg) and pkg != "Waydroid":
            return pkg
    st = get_runtime_state(home_dir)
    pkg = str(st.get("package") or "").strip()
    return pkg if _valid_pkg(pkg) else None


def top_android_package():
    """Nyers előtérbeli Android csomagnév (fallback nélkül, gyökér-Vissza felismeréshez)."""
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return None
    if _fast_container_state() != "running":
        return None
    rc, out, _ = _run(["sudo", "-n", ROOT_HELPER, "android-window", "top"], timeout=6)
    if rc != 0:
        return None
    val = (out or "").strip().splitlines()
    return val[-1].strip() if val else "none"


def mark_opening(pkg):
    """Nem blokkoló jelzés a főszálról: a csomagot most nyitják meg, a korábbi bezárás kimarad."""
    p = str(pkg or "").strip()
    if not p:
        return 0
    with _OPEN_LOCK:
        seq = next(_OPENS)
        _OPENED[""] = _OPENED[p] = seq
        return seq


def note_opening(pkg):
    """A megnyitás ELSŐ lépése: a korábban kért, még hátralévő bezárás kimarad, a már futót megvárja."""
    p = str(pkg or "").strip()
    mark_opening(p)
    if _closing_pkg == p:
        with _CLOSE_LOCK:
            pass


def _opened_snapshot(pkg):
    with _OPEN_LOCK:
        return _OPENED.get(pkg, 0), _OPENED[""]


def is_close_superseded(ticket):
    """Igaz, ha a bezárás kérése óta ugyanezt az appot már újra megnyitották."""
    if not isinstance(ticket, dict):
        return False
    pkg = ticket.get("pkg") or ""
    opened = ticket.get("opened") or (0, 0)
    with _OPEN_LOCK:
        return _OPENED.get(pkg, 0) != opened[0]


def is_any_opened_since(ticket):
    """Igaz, ha a bezárás kérése óta bármilyen Android-appot megnyitottak."""
    if not isinstance(ticket, dict):
        return False
    opened = ticket.get("opened") or (0, 0)
    with _OPEN_LOCK:
        return _OPENED[""] != opened[1]


def begin_close_app(pkg, home_dir=None, keep_hidden=True):
    """A bezárás azonnali, nem blokkoló része: kiveszi a csomagot a futók közül és szól a felületnek.

    Visszaadja a háttérben befejezendő művelet jegyét (`finish_close_app`), vagy None-t hibás csomagnál.
    """
    pkg = str(pkg or "").strip()
    if not valid_package(pkg):
        return None
    opened = _opened_snapshot(pkg)
    started_at = time.monotonic()
    was_open = pkg in get_open_packages(home_dir=home_dir)
    try:
        import window_thumbs as pth_thumbs
        pth_thumbs.delete_thumb(pth_thumbs.thumb_key(android_pkg=pkg))
    except Exception:  # noqa: S110  # opcionális bélyegkép-takarítás bezáráskor
        pass
    _clear_live_package(pkg)
    rem = remove_open_package(pkg, home_dir=home_dir)
    pth_event_log.log_event("app", "close", "android", kind="android", pkg=pkg, remaining=len(rem), keep_hidden=bool(keep_hidden))
    return {
        "pkg": pkg,
        "opened": opened,
        "rem": rem,
        "was_open": was_open,
        "started_at": started_at,
        "home_dir": home_dir,
    }


def finish_close_app(ticket, keep_hidden=True, wait=True):
    """A bezárás Wayland- és Android-oldali befejezése egy korábbi `begin_close_app` jegyhez."""
    if not isinstance(ticket, dict):
        return False
    if is_close_superseded(ticket):
        pth_event_log.log_event("app", "close_skipped", "android", kind="android", pkg=ticket.get("pkg") or "", reason="reopened")
        return True
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return True
    st = _fast_container_state()
    if st not in ("running", "frozen"):
        return True
    if keep_hidden and not is_any_opened_since(ticket):
        _minimize_android(ticket["pkg"])
    args = (
        ticket["pkg"], ticket["opened"], ticket["rem"], keep_hidden,
        ticket["home_dir"], ticket["was_open"], ticket["started_at"],
    )
    if not wait:
        threading.Thread(target=_close_running, args=args, daemon=True).start()
        return True
    return _close_running(*args)


def close_app(pkg, home_dir=None, keep_hidden=True, wait=True, ticket=None):
    """Bezár egy konkrét Android alkalmazást (csak azt az egyet, a többi futva marad).

    `keep_hidden=True` (alapértelmezett): ha marad más nyitott Android-app, NEM hozza
    előtérbe magától, hanem a Waydroid ablakot lerakja, hogy a többi app a háttérben
    éljen tovább (Appváltóból bármikor visszahozható) és a felhasználó az originre térjen.
    Élő app Wayland-felületét SOHA nem zárja be erőszakkal (`wlrctl toplevel close`), mert
    az `xdg_toplevel_handle_close` kiválthatja a `hwcomposer.waydroid.so` SIGSEGV-jét:
    az utolsó app leállásakor a Waydroid maga zárja be a felületet. Ha más app nyitva marad, a
    Waydroid ott hagyja a leállított app ablakát: azt a bezárás szünteti meg, de csak ha az app
    minden folyamata igazoltan leállt (`_close_dead_windows`).

    Alvó Androidnál a futásjel azonnal eltűnik, az ablak lekerül, aztán az Android felébred,
    bezárja az appot, és az alvásfigyelő a szokásos tétlenség után altatja vissza.
    `wait=False`: az Android-oldali bezárás háttérszálon fut, a hívó nem vár rá.
    Álló Android bezárásért nem indul el.
    """
    if ticket is None:
        ticket = begin_close_app(pkg, home_dir=home_dir, keep_hidden=keep_hidden)
    if ticket is None:
        return False
    return finish_close_app(ticket, keep_hidden=keep_hidden, wait=wait)


def _clear_live_package(pkg=""):
    """Törli a bezárt csomagnevet a teljes képernyő figyelőjének állapotfájljából, hogy a fejléc ne mutassa tovább."""
    try:
        import fullscreen_watch as pth_fs
        st = pth_fs.read_state()
        cur = str(st.get("pkg") or "").strip()
        if cur and (not pkg or cur == pkg):
            st["pkg"] = ""
            st["pkg_ts"] = time.time()
            pth_fs.write_state(st)
    except Exception:  # noqa: S110  # opcionális állapotfájl-frissítés
        pass


def _minimize_android(pkg=None):
    """Lerakja a csomag (vagy minden Android-app) ablakát; a kompozitor végzi, így alvó Androidnál is megy."""
    try:
        import toplevels as pth_toplevels
        if pkg is None:
            pth_toplevels.minimize_android_windows()
        else:
            pth_toplevels.minimize_matching_windows(
                lambda h: str(h.get("app_id") or "").strip().lower() in ("waydroid", f"waydroid.{pkg}".lower()))
    except Exception as e:
        pth_event_log.log_event("android", "minimize_err", "android", ok=False, err=str(e))


def app_processes(pkg, proc="/proc"):
    """Az app futó folyamatai (pid, indulási idő) párokként; a konténeré a gépen is látszanak."""
    out = set()
    for pid in filter(str.isdigit, os.listdir(proc)):
        try:
            with open(f"{proc}/{pid}/cmdline", "rb") as f:
                name = f.read(256).split(b"\0", 1)[0].decode("utf-8", "replace").strip()
            if name != pkg and not name.startswith(pkg + ":"):
                continue
            with open(f"{proc}/{pid}/stat", encoding="utf-8", errors="replace") as f:
                out.add((pid, f.read().rsplit(")", 1)[1].split()[19]))
        except (OSError, IndexError):
            continue        # közben kilépett
    return out


def _close_dead_windows(pkg, wins, procs, reopened, processes=app_processes, sleep=time.sleep):
    """A leállított app bezárás előtti ablakainak (`wins`) megszüntetése; az eredmény szava a naplóba is kerül.

    A Waydroid csak az utolsó app után zárja be az ablakot. Élő appéhoz nem nyúlunk: a bezárás előtti
    folyamatainak (`procs`) mind el kell tűnnie. Az újranyitott app új ablakot kap, az nincs a listában."""
    import toplevels as pth_toplevels
    if not wins:
        return "none"

    def left():
        now = {w.get("identifier") for w in pth_toplevels.list_windows()}
        return [w for w in wins if w["identifier"] in now]

    res = "no_process" if not procs else "alive"
    for _ in range(40 if procs else 0):
        if not procs & processes(pkg):
            res = "dead"
            break
        sleep(0.05)
    gone = False
    for _ in range(12):             # amit a Waydroid maga zár be, azt megvárjuk
        gone = not left()
        if gone:
            break
        sleep(0.05)
    if gone:
        return "self"
    if res == "dead":
        if reopened():
            res = "reopened"        # a régi ablakot a fullscreen_watch.py zárja be, ha az új már rajzol
        else:
            pth_toplevels.close_dead_surfaces(left())
            sleep(0.15)
            res = "closed" if not left() else "stuck"
    pth_event_log.log_event("android", "dead_window", "android", ok=res in ("closed", "reopened"), pkg=pkg, res=res,
                            n=len(wins), procs=len(procs))
    return res


def _android_windows_of(pkg):
    """Az app ablakai, amelyeknek van állandó azonosítójuk."""
    try:
        import toplevels as pth_toplevels
        return [w for w in pth_toplevels.list_windows()
                if w.get("identifier") and str(w.get("app_id") or "").strip().lower() == f"waydroid.{pkg}".lower()]
    except Exception as e:
        pth_event_log.log_event("android", "dead_window", "android", ok=False, pkg=pkg, err=str(e))
        return []


def _close_running(pkg, opened, rem, keep_hidden, home_dir=None, was_open=True, started_at=0.0):
    """A bezárás Androidot igénylő része; `opened`: a megnyitások állása a bezárás kérésekor."""
    global _LAST_CLOSE_TS, _closing_pkg

    def _pkg_reopened():
        with _OPEN_LOCK:
            return _OPENED.get(pkg, 0) != opened[0]

    def _replaced():
        with _OPEN_LOCK:
            return _OPENED[""] != opened[1]     # közben Android-app nyílt: az ablaka nem kerülhet le

    def _maybe_restore():
        if not was_open or _pkg_reopened():
            return
        if started_at > 0.0 and _LAST_SESSION_STOP_TS >= started_at:
            return
        if _fast_container_state() not in ("running", "frozen"):
            return
        now_pkgs = get_open_packages(home_dir=home_dir)
        same_front = (not now_pkgs) or (bool(rem) and now_pkgs[0] == rem[0])
        _restore_open_package(pkg, home_dir=home_dir, as_front=(not _replaced() and same_front))

    woke = False
    with _CLOSE_LOCK:
        _closing_pkg = pkg
        try:
            if _fast_container_state() == "frozen":
                woke = unfreeze()
                pth_event_log.log_event("android", "wake_to_close", "android", ok=woke, pkg=pkg)
                if not woke:
                    _maybe_restore()
                    return False
            if _pkg_reopened():
                pth_event_log.log_event("app", "close_skipped", "android", kind="android", pkg=pkg, reason="reopened")
                return True
            _LAST_CLOSE_TS = time.monotonic()
            wins, procs = _android_windows_of(pkg), app_processes(pkg) if os.path.isdir("/proc") else set()
            rc, _, _ = _run(
                ["sudo", "-n", ROOT_HELPER, "android-window", "close-only", pkg],
                timeout=ROOT_LXC_TIMEOUT,
            )
            if rc != 0:
                _maybe_restore()
        finally:
            _closing_pkg = ""
            if woke:
                _spawn_wake_maintenance(delay_s=WAKE_CLOSE_MAINT_S)

    if rem:
        if not keep_hidden:
            mode, cw, ch = app_window_geometry(rem[0], home_dir=home_dir)
            _run(
                ["sudo", "-n", ROOT_HELPER, "android-window", "launch-keep", rem[0], mode, str(cw), str(ch)],
                timeout=ROOT_LXC_TIMEOUT,
            )
        elif not _replaced():
            _minimize_android()
    else:
        # Utolsó appnál megvárjuk, amíg a Waydroid maga szünteti meg a Wayland felületet (~0,5 mp)
        for _ in range(16):
            if not waydroid_window_ids() or _replaced():
                break
            time.sleep(0.05)
        if waydroid_window_ids() and not _replaced():
            _minimize_android()
    if rc == 0:
        _close_dead_windows(pkg, wins, procs, _pkg_reopened)
    return rc == 0


def close_active(home_dir=None):
    """Bezárja az éppen futó Android appot (force-stop), a konténer futva marad."""
    st = get_runtime_state(home_dir)
    pkg = str(st.get("package") or "").strip()
    if not valid_package(pkg):
        try:
            import toplevels as pth_toplevels
            w = pth_toplevels.active_window(pth_toplevels.list_windows())
            aid = str((w or {}).get("app_id") or "").strip()
            if aid.lower().startswith("waydroid."):
                pkg = aid.split(".", 1)[1].strip()
        except Exception:  # noqa: S110  # legjobb erőfeszítéses toplevel-lekérdezés
            pass
    if valid_package(pkg):
        return close_app(pkg, home_dir=home_dir)
    pkg = active_android_package(home_dir) or str(st.get("package") or "").strip()
    _clear_live_package(pkg if valid_package(pkg) else "")
    clear_runtime_state(home_dir)
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return True
    _minimize_android()
    st = detailed_status()
    if st != "running" and not (st == "frozen" and unfreeze()):
        return True
    target = pkg if _valid_pkg(pkg) and pkg != "Waydroid" else "Waydroid"
    rc, _, _ = _run(
        ["sudo", "-n", ROOT_HELPER, "android-window", "close", target],
        timeout=ROOT_LXC_TIMEOUT,
    )
    for _ in range(16):
        if not waydroid_window_ids():
            break
        time.sleep(0.05)
    if waydroid_window_ids():
        try:
            import toplevels as pth_toplevels
            pth_toplevels.minimize_android_windows()
        except Exception as e:
            pth_event_log.log_event("android", "minimize_err", "android", ok=False, err=str(e))
    return rc == 0


def _host_timezone():
    """Gazda időzóna (/etc/timezone), alapértelmezett: Europe/Budapest."""
    tz = ""
    try:
        with open("/etc/timezone", encoding="utf-8", errors="replace") as f:
            tz = f.read().strip()
    except OSError:
        pass
    if tz and re.fullmatch(r"[A-Za-z][A-Za-z0-9_./+-]{0,63}", tz) and ".." not in tz:
        return tz
    return "Europe/Budapest"


def ensure_waydroid_props(cfg_path=WAYDROID_CFG, base_prop_path=WAYDROID_BASE_PROP,
                          density=None, home_dir=None, settings_path=None,
                          width=None, height=None):
    """Beállítja a tartós Waydroid tulajdonságokat (fix kijelzőméret, rendszersávok, DPI, ablakmód).

    A `persist.waydroid.width`/`height` rögzíti a hwcomposer kijelzőméretét, így a Wayland
    ablakműveletek soha nem váltanak ki hotplugot vagy SurfaceFlinger-összeomlást.
    A `qemu.hw.mainkeys=0` és a `cmd overlay fabricate` valódi Android rendszersávokat ad
    pontosan a mi fejlécünk és alsó sávunk alá.
    """
    del settings_path
    dpi = str(int(density) if density is not None else recommended_density(home_dir))
    if width is not None and height is not None:
        disp_w, disp_h = int(width), int(height)
    else:
        disp_w, disp_h, _dh = window_dimensions(home_dir)
    want = {
        "qemu.hw.mainkeys": "0",
        "persist.waydroid.width": str(max(240, disp_w)),
        "persist.waydroid.height": str(max(200, disp_h)),
        "ro.sf.lcd_density": dpi,
        "persist.sys.locale": "hu-HU",
        "persist.sys.timezone": _host_timezone(),
        "persist.waydroid.multi_windows": "false",
        "persist.waydroid.no_background_subsurface": "true",
        "ro.surface_flinger.has_wide_color_display": "false",
        "ro.surface_flinger.use_color_management": "false",
        "ro.surface_flinger.has_HDR_display": "false",
    }
    changed = False

    if cfg_path and os.path.isfile(cfg_path):
        # A waydroid saját tools.config.load() kisbetűs (optionxform=str.lower, strict=True)
        # ConfigParser-t használ: kisbetűs kulcsokkal és strict=False olvasással javítjuk a
        # meglévő kis-/nagybetűs duplikátumokat (pl. has_HDR_display / has_hdr_display) is.
        raw_before = ""
        try:
            with open(cfg_path, encoding="utf-8", errors="replace") as f:
                raw_before = f.read()
        except OSError:
            raw_before = ""
        cp = configparser.ConfigParser(strict=False)
        cp.read_string(raw_before)
        if "properties" not in cp:
            cp["properties"] = {}
        props = cp["properties"]
        had_case_dup = False
        in_props = False
        seen_low = set()
        for ln in raw_before.splitlines():
            s = ln.strip()
            if s.startswith("[") and s.endswith("]"):
                in_props = (s[1:-1].strip().lower() == "properties")
                continue
            if in_props and "=" in s and not s.startswith(("#", ";")):
                k_raw = s.split("=", 1)[0].strip()
                if k_raw != k_raw.lower() or k_raw.lower() in seen_low:
                    had_case_dup = True
                seen_low.add(k_raw.lower())
        cfg_changed = had_case_dup
        for k, v in want.items():
            kl = k.lower()
            if props.get(kl) != v:
                props[kl] = v
                cfg_changed = True
        if cfg_changed:
            buf = io.StringIO()
            cp.write(buf)
            _atomic_write(cfg_path, buf.getvalue())
            changed = True

    if base_prop_path and os.path.isfile(base_prop_path):
        with open(base_prop_path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
        out = []
        seen = set()
        want_low = {k.lower(): k for k in want}
        file_changed = False
        for ln in lines:
            s = ln.strip()
            if "=" in s and not s.startswith("#"):
                k_cur = s.split("=", 1)[0].strip()
                matched = want_low.get(k_cur.lower())
            else:
                matched = None
            if matched:
                if matched not in seen:
                    target = f"{matched}={want[matched]}"
                    out.append(target)
                    if s != target:
                        file_changed = True
                    seen.add(matched)
                else:
                    file_changed = True
            else:
                out.append(ln)
        for k, v in want.items():
            if k not in seen:
                out.append(f"{k}={v}")
                file_changed = True
        if file_changed:
            _atomic_write(base_prop_path, "\n".join(out) + "\n")
            changed = True
    return changed


def _fast_container_state():
    """Gyors konténer-állapot olvasás (cgroup v2, 0 sudo), visszaeséssel detailed_status()-ra."""
    if not os.environ.get("PTH_TEST"):
        try:
            import android_sleep as pth_sleep
            cg = pth_sleep.read_cgroup_waydroid_state()
            if cg in ("RUNNING", "FROZEN", "STOPPED"):
                return cg.lower()
        except Exception:  # noqa: S110  # cgroup nem kötelező, lentebb van visszaesési ág
            pass
    return detailed_status()


def _session_tuned_flag_path(home_dir=None):
    rd = os.environ.get("XDG_RUNTIME_DIR")
    if rd and os.path.isdir(rd):
        return os.path.join(rd, "pi5-touch-home", "android-session-tuned")
    home = home_dir or _user_home()
    return os.path.join(home, ".cache/pi5-touch-home/android-session-tuned")


def _mark_session_tuned(home_dir=None):
    p = _session_tuned_flag_path(home_dir)
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(str(int(time.time())) + "\n")
    except OSError:
        pass


def _is_session_tuned(home_dir=None):
    return os.path.isfile(_session_tuned_flag_path(home_dir))


def _clear_session_tuned(home_dir=None):
    try:
        os.remove(_session_tuned_flag_path(home_dir))
    except OSError:
        pass


def _spawn_wake_maintenance(delay_s=0.0):
    """Ébredés utáni háttér-karbantartás (hálózat, sötét mód, hangerő) blokkolás nélkül."""
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return

    def _work():
        try:
            time.sleep(delay_s)
            heal_network()
            sync_night_mode()
            sync_media_volume()
            if not library_mount_active():
                _run(["sudo", "-n", ROOT_HELPER, "android-mount"], 20)
        except Exception as e:
            pth_event_log.log_event("android", "wake_maint_err", "android", ok=False, err=str(e))

    threading.Thread(target=_work, daemon=True).start()


def find_existing_window(pkg, wins=None, home_dir=None):
    """Visszaadja a csomaghoz tartozó meglévő Wayland toplevel dict-et, vagy None-t."""
    pkg = str(pkg or "").strip()
    if not valid_package(pkg):
        return None
    if wins is None:
        if os.environ.get("PTH_TEST") or not os.environ.get("WAYLAND_DISPLAY"):
            return None
        try:
            import toplevels as pth_toplevels
            wins = pth_toplevels.list_windows()
        except Exception:
            return None
    want = f"waydroid.{pkg}".lower()
    rt = get_runtime_state(home_dir) or {}
    if isinstance(rt.get("open_packages"), list):
        if pkg not in rt["open_packages"]:
            return None
    elif not rt:
        return None
    st_pkg = str(rt.get("package") or "").strip()
    waydroid_wins = [
        w for w in (wins or ())
        if str(w.get("app_id") or "").strip().lower() == "waydroid"
        or str(w.get("app_id") or "").strip().lower().startswith("waydroid.")
    ]
    if not waydroid_wins:
        return None
    # Ha több Waydroid ablak van, pontos csomag-egyezést keresünk; ha egyablakos
    # (multi_windows=false), akkor az aktuálisan előtérben lévő csomagnál az egyetlen ablakot adjuk.
    if len(waydroid_wins) > 1:
        same = [w for w in waydroid_wins if str(w.get("app_id") or "").strip().lower() == want]
        # Bezárás után a régi felület halottan megmaradhat: újranyitott appnál a legújabb az élő
        return max(same, key=lambda w: w.get("seq", 0)) if same else None
    w0 = waydroid_wins[0]
    aid0 = str(w0.get("app_id") or "").strip().lower()
    if st_pkg:
        return w0 if st_pkg == pkg else None
    return w0 if aid0 == want else None


def activate_existing_window(pkg, wins=None, home_dir=None):
    """Ha a kért Android-app ablaka már létezik (lerakva vagy háttérben), azonnal aktiválja.

    Fagyasztott konténernél előbb felébreszti (~77 ms) és háttérben ellenőrzi a hálózatot.
    Visszaadja, hogy talált és aktivált-e meglévő ablakot.
    """
    note_opening(str(pkg or "").strip())
    win = find_existing_window(pkg, wins=wins, home_dir=home_dir)
    if not win:
        return False
    if _fast_container_state() == "frozen":
        unfreeze()
        _spawn_wake_maintenance()
    ok = False
    try:
        import toplevels as pth_toplevels
        ok = bool(pth_toplevels.activate_window(win))
    except Exception:
        ok = False
    if not ok and win.get("app_id"):
        rc, _, _ = _run(["wlrctl", "toplevel", "focus", str(win["app_id"])], 2)
        ok = rc == 0
    if ok:
        record_open_package(pkg, home_dir=home_dir)
        pth_event_log.log_event("app", "activate", "android", kind="android", pkg=pkg, fast=True)
    return ok


def _focus_window(pkg, wait_s=0.0, mode=None, exact_pkg=False):
    """Ha a Waydroid ablak létezik (pl. minimalizálva), előrehozza."""
    del mode
    if os.environ.get("PTH_TEST") or not os.environ.get("WAYLAND_DISPLAY"):
        return False
    want_pkg = f"waydroid.{pkg}".lower()
    deadline = time.monotonic() + max(0.0, float(wait_s))
    while True:
        ids = waydroid_window_ids()
        if ids:
            target = next((aid for aid in ids if aid.lower() == want_pkg), None)
            if target is None and not exact_pkg:
                target = next((aid for aid in ids if aid.lower() == "waydroid"), None)
            if target is None and not exact_pkg:
                target = ids[0]
            if target is not None:
                import toplevels as pth_toplevels
                if not pth_toplevels.activate_window({"app_id": target}):
                    _run(["wlrctl", "toplevel", "focus", target], 2)
                return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.04)


def _session_lock_path(home_dir=None):
    rd = os.environ.get("XDG_RUNTIME_DIR")
    if rd and os.path.isdir(rd):
        return os.path.join(rd, "pi5-touch-home-android-session.lock")
    home = home_dir or _user_home()
    return os.path.join(home, ".cache/pi5-touch-home/android-session.lock")


class SessionLock:
    """Felhasználói zár (flock) az Android munkamenet indítására / leállítására, hogy két
    folyamat (csempe, gyorsbillentyű, automatikus indítás, Beállítások) ne indítson egyszerre
    két 'waydroid session start'-ot. Legfeljebb wait_s ideig vár; utána .ok == False."""

    def __init__(self, wait_s=0.0, path=None, on_wait=None):
        self.wait_s = max(0.0, float(wait_s))
        self.path = path or os.environ.get("PTH_ANDROID_SESSION_LOCK") or _session_lock_path()
        self.on_wait = on_wait
        self.fd = None
        self.ok = False

    def __enter__(self):
        if fcntl is None:
            self.ok = True
            return self
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            self.fd = os.open(self.path, os.O_WRONLY | os.O_CREAT, 0o600)
        except OSError:
            self.ok = True  # zár nélkül is működjön (pl. csak olvasható home)
            return self
        deadline = time.monotonic() + self.wait_s
        waited = False
        while True:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.ok = True
                return self
            except OSError:
                if not waited and self.on_wait:
                    waited = True
                    try:
                        self.on_wait()
                    except Exception:  # noqa: S110  # legjobb erőfeszítéses várakozási jelzés
                        pass
                if time.monotonic() >= deadline:
                    return self
                time.sleep(0.2)

    def __exit__(self, *_exc):
        if self.fd is not None:
            try:
                os.close(self.fd)  # a zár a lezárással felszabadul
            except OSError:
                pass
            self.fd = None
        return False


def start_session_and_wait(timeout=DEFAULT_TIMEOUT, on_progress=None):
    """Elindítja a Waydroidot ha áll (vagy felébreszti ha alszik), és megvárja a betöltést.
    Egyszerre csak egy indítás futhat (SessionLock); a később érkező megvárja az elsőt.

    Visszaadja: (siker_bool, magyar_uzenet).
    """
    if not is_installed():
        return False, "Az Android nincs telepítve"
    t_end = time.monotonic() + max(10, int(timeout))

    def _waiting():
        if on_progress:
            on_progress("Android betöltése…")

    with SessionLock(wait_s=max(10, int(timeout)), on_wait=_waiting) as lk:
        if not lk.ok:
            return False, f"Az Android indítása már folyamatban van ({timeout} mp időkorlát)"
        left = max(10, int(t_end - time.monotonic()))
        return _start_session_locked(left, on_progress)


def _net_restart_flag_path(home_dir=None):
    rd = os.environ.get("XDG_RUNTIME_DIR")
    if rd and os.path.isdir(rd):
        return os.path.join(rd, "pi5-touch-home", "android-net-restart-attempted")
    home = home_dir or _user_home()
    return os.path.join(home, ".cache/pi5-touch-home/android-net-restart-attempted")


def net_restart_attempted(home_dir=None):
    """Igaz, ha ebben a munkamenetben már lefutott egy netd_broken miatti újraindítás."""
    return os.path.exists(_net_restart_flag_path(home_dir))


def mark_net_restart_attempted(home_dir=None):
    flag_p = _net_restart_flag_path(home_dir)
    try:
        os.makedirs(os.path.dirname(flag_p), exist_ok=True)
        with open(flag_p, "w", encoding="utf-8") as f:
            f.write(str(int(time.time())) + "\n")
    except OSError:
        pass


NET_LOG_MAX_BYTES = 1024 * 1024


def _log_net_heal(msg, home_dir=None):
    home = home_dir or _user_home()
    log_p = os.path.join(home, ".cache/pi5-touch-home/android-net.log")
    try:
        os.makedirs(os.path.dirname(log_p), exist_ok=True)
        try:
            if os.path.getsize(log_p) >= NET_LOG_MAX_BYTES:
                os.replace(log_p, log_p + ".1")
        except OSError:
            pass
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(log_p, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {msg}\n")
    except OSError:
        pass


def _start_session_locked(timeout, on_progress):
    st = _fast_container_state()
    woke_from_frozen = False
    if st == "frozen":
        if on_progress:
            on_progress("Android ébresztése…")
        unfreeze()
        woke_from_frozen = True
        st = _fast_container_state()

    if st == "running":
        if _is_session_tuned():
            if woke_from_frozen:
                _spawn_wake_maintenance()
            return True, "Android kész"
        if is_boot_completed():
            if woke_from_frozen:
                _mark_session_tuned()
                _spawn_wake_maintenance()
                return True, "Android kész"
            net_st = heal_network()
            if net_st == "netd_broken":
                if net_restart_attempted():
                    _log_net_heal("netd_broken: a helyreállító újraindítás már lefutott egyszer ebben a munkamenetben, újabb újraindítás kihagyva")
                    sync_tune()
                    _mark_session_tuned()
                    return True, "Android kész"
                mark_net_restart_attempted()
                _log_net_heal("netd_broken: egyszeri helyreállító újraindítás indítása")
                if on_progress:
                    on_progress("Android hálózat újraindítása…")
                _stop_session_locked(clear_net_flag=False)
                st = "stopped"
            else:
                if not _is_session_tuned():
                    sync_tune()
                _mark_session_tuned()
                return True, "Android kész"

    deadline = time.monotonic() + max(10, int(timeout))

    if st == "stopped":
        _clear_session_tuned()
        sync_tune()
        if on_progress:
            on_progress("Android indítása…")
        pth_event_log.log_event("android", "session_start", "android")
        try:
            pth_settings.spawn_detached(pth_settings.own_scope(["waydroid", "session", "start"]))
        except OSError as e:
            return False, f"Android indítási hiba: {e}"

    saw_running = (_fast_container_state() == "running")
    if saw_running and on_progress:
        on_progress("Android betöltése…")

    while time.monotonic() < deadline:
        if not saw_running:
            cur = _fast_container_state()
            if cur == "frozen":
                unfreeze()
                cur = _fast_container_state()
            if cur == "running":
                saw_running = True
                if on_progress:
                    on_progress("Android betöltése…")
        if saw_running and is_boot_completed():
            sync_tune()
            _mark_session_tuned()
            heal_network()
            return True, "Android kész"
        time.sleep(1.0)

    if not saw_running:
        return False, f"Az Android nem indult el ({timeout} mp időkorlát)"
    return False, f"Az Android nem töltött be időben ({timeout} mp)"


def _gfx_recover_flag_path(home_dir=None):
    rd = os.environ.get("XDG_RUNTIME_DIR")
    if rd and os.path.isdir(rd):
        return os.path.join(rd, "pi5-touch-home", "android-gfx-recover-ts")
    home = home_dir or _user_home()
    return os.path.join(home, ".cache/pi5-touch-home/android-gfx-recover-ts")


GFX_RECOVER_COOLDOWN_S = 180.0


def should_recover_graphics_crash(now=None, cooldown_s=GFX_RECOVER_COOLDOWN_S, flag_path=None):
    """Igaz, ha szabad egyszeri Android-újraindítást végezni grafikus összeomlás után.

    Megakadályozza a percenként ismétlődő újraindulási kört (legalább `cooldown_s`
    szünet kell két automatikus helyreállítás között).
    """
    fp = flag_path or _gfx_recover_flag_path()
    t = time.time() if now is None else float(now)
    try:
        with open(fp, encoding="utf-8") as f:
            last = float((f.read() or "0").strip())
        if (t - last) < float(cooldown_s):
            return False
    except (OSError, ValueError):
        pass
    return True


def _record_gfx_recover_ts(now=None, flag_path=None):
    fp = flag_path or _gfx_recover_flag_path()
    t = time.time() if now is None else float(now)
    try:
        os.makedirs(os.path.dirname(fp), exist_ok=True)
        _atomic_write(fp, f"{t:.3f}\n")
    except OSError:
        pass


def recover_android_session(on_notify=None, timeout=DEFAULT_TIMEOUT,
                            cooldown_s=GFX_RECOVER_COOLDOWN_S, flag_path=None,
                            now=None, stop_fn=None, start_fn=None):
    """Egyszeri, tiszta Android-munkamenet újraindítás grafikus összeomlás után."""
    if not should_recover_graphics_crash(now=now, cooldown_s=cooldown_s, flag_path=flag_path):
        pth_event_log.log_event("android", "gfx_recover_skip", "android", reason="cooldown")
        return False, "cooldown"
    _record_gfx_recover_ts(now=now, flag_path=flag_path)
    pth_event_log.log_event("android", "gfx_recover_start", "android")
    if callable(on_notify):
        try:
            on_notify("Az Android újraindul…")
        except Exception:  # noqa: S110
            pass
    if stop_fn is not None:
        stop_fn()
    else:
        with SessionLock(wait_s=15) as lk:
            if lk.ok:
                _stop_session_locked()
    if start_fn is not None:
        return start_fn(timeout=timeout)
    return start_session_and_wait(timeout=timeout)


def _waydroid_cli_launch_ok(rc, out, err):
    """Igaz, ha a `waydroid app launch` valóban sikerült (nem dobott Python/session hibát)."""
    if rc != 0:
        return False
    combined = f"{out or ''}\n{err or ''}".lower()
    for bad in ("runtimeerror", "traceback", "already tracking a session", "error:"):
        if bad in combined:
            return False
    return True


def _session_owner_alive():
    """Igaz, ha fut a `waydroid session start` folyamata (ő birtokolja az id.waydro.Session nevet)."""
    rc, out, _ = _run([
        "busctl", "--user", "call", "org.freedesktop.DBus", "/org/freedesktop/DBus",
        "org.freedesktop.DBus", "NameHasOwner", "s", "id.waydro.Session",
    ], 3)
    return rc == 0 and out.split() == ["b", "true"]


def _cli_app_launch(pkg):
    """Tartalék indítás a `waydroid app launch` paranccsal, csak élő munkamenetnél.

    Munkamenet nélkül ez a parancs maga indítaná el az Androidot, és ő lenne a munkamenet: az
    időkorlát leállítaná, az Android pedig gazdátlanul futna tovább. A zár azt is kizárja, hogy egy
    másik szál épp most állítsa le vagy indítsa újra a munkamenetet.
    """
    with SessionLock(wait_s=0) as lk:
        if not lk.ok or not _session_owner_alive():
            return 1, "", ""
        return _run(["waydroid", "app", "launch", pkg], 15)


def _is_missing_pkg_error(text):
    low = str(text or "").lower()
    return any(tok in low for tok in ("does not exist", "unable to resolve", "no activity found", "not found"))


def _is_session_broken_error(text):
    """Igaz, ha a hibakimenet törött SurfaceFlinger/hwcomposer vagy session állapotra utal."""
    low = str(text or "").lower()
    return any(tok in low for tok in (
        "dead_object",
        "outofresourcesexception",
        "broken pipe",
        "deadsystemexception",
        "failed to transact",
        "already tracking",
    ))


def launch_app(pkg, timeout=DEFAULT_TIMEOUT, on_progress=None, cancel_ev=None, superseded=None):
    """Elindítja az Androidot (ha áll), megvárja a betöltést, majd megnyitja az appot.

    `superseded()` igaz, ha a gazda az Android betöltése közben már másik appot kért: ilyenkor ezt
    nem nyitjuk meg, különben az új app elé ugrana, és a fejléc meg az X is ehhez tartozna.
    """
    pkg = str(pkg or "").strip()
    if not pkg:
        return False, "Hiányzó Android csomagnév"
    if not valid_package(pkg):
        return False, "Érvénytelen Android csomagnév"

    # Ha már létezik az app ablaka (lerakva vagy háttérben), csak aktiváljuk (< 0,5 mp).
    if superseded is not None and superseded():
        return False, ""
    if activate_existing_window(pkg):
        return True, "Előtérbe hozva"
    st_before = _fast_container_state()
    was_ready = st_before in ("running", "frozen")

    ok, msg = start_session_and_wait(timeout=timeout, on_progress=on_progress)
    if not ok:
        return False, msg
    if superseded is not None and superseded():
        return False, ""

    if on_progress:
        on_progress("Alkalmazás megnyitása…")

    mode, cw, ch = app_window_geometry(pkg)
    use_helper = (not os.environ.get("PTH_TEST")) and os.path.isfile(ROOT_HELPER)

    # Ha most ébredt fel az Android, az ActivityManager néha 1-2 mp-cel később fogad launch-ot
    attempts = 1 if was_ready else 3
    simple_retried = False
    retried_session = False
    last_err = ""
    log_err = ""
    i = 0
    while i < attempts:
        if superseded is not None and superseded():
            return False, ""
        if use_helper:
            cmd = [
                "sudo", "-n", ROOT_HELPER, "android-window", "launch-keep", pkg,
                mode, str(cw), str(ch),
            ]
        else:
            cmd = ["waydroid", "app", "launch", pkg]
        with _LAUNCH_LOCK:
            if superseded is not None and superseded():
                return False, ""
            record_open_package(pkg)
            tried_at = time.monotonic()
            rc, out, err = _run(cmd, ROOT_LXC_TIMEOUT if use_helper else 15)
            if superseded is not None and superseded():
                return False, ""
            if (rc == 0 if use_helper else _waydroid_cli_launch_ok(rc, out, err)):
                recently_closed = (
                    _LAST_CLOSE_TS > 0.0
                    and (time.monotonic() - _LAST_CLOSE_TS) < _RECENT_CLOSE_RETRY_WINDOW_S
                )
                focused = _focus_window(pkg, wait_s=1.2 if recently_closed else 0.6, exact_pkg=False)
                if superseded is not None and superseded():
                    return False, ""

                def _still_waiting():
                    if cancel_ev is not None and cancel_ev.is_set():
                        return False
                    if superseded is not None and superseded():
                        return False
                    rt_pkg = str((get_runtime_state() or {}).get("package") or "").strip()
                    return rt_pkg == pkg

                # Play Áruház bezárása után azonnal indított appnál a korábbi felület bontása
                # elnyelheti az első am start-ot: csak akkor próbáljuk újra 1×, ha valóban most
                # zárult be Android-app és a gazda még mindig erre az appra vár.
                if (
                    use_helper
                    and recently_closed
                    and not focused
                    and _still_waiting()
                    and not os.environ.get("PTH_TEST")
                    and os.environ.get("WAYLAND_DISPLAY")
                    and not waydroid_window_ids()
                ):
                    time.sleep(0.35)
                    if _still_waiting() and not waydroid_window_ids():
                        _run(cmd, ROOT_LXC_TIMEOUT)
                        if superseded is not None and superseded():
                            return False, ""
                        _focus_window(pkg, wait_s=1.8, exact_pkg=False)
                ensure_fixed_window_size(cw, ch, app_id=f"waydroid.{pkg}", wait_s=1.5, retry_after_s=0.35)
                pth_event_log.log_event("app", "launch", "android", kind="android", pkg=pkg, ok=True)
                return True, "Elindítva"
            combined_err = f"{err or ''}\n{out or ''}".strip()
            broken = _is_session_broken_error(combined_err)
            if use_helper and i == 0 and not _is_missing_pkg_error(combined_err) and not broken:
                rc2, out2, err2 = _cli_app_launch(pkg)
                if superseded is not None and superseded():
                    return False, ""
                if _waydroid_cli_launch_ok(rc2, out2, err2):
                    # A waydroid CLI felülírhatja a policy_control-t immersive.status=*-ra
                    if use_helper:
                        bar_h, dock_h = display_bars_px()
                        _run(["sudo", "-n", ROOT_HELPER, "android-bars", "apply", str(bar_h), str(dock_h)], 15)
                    if superseded is not None and superseded():
                        return False, ""
                    _focus_window(pkg, wait_s=0.6, exact_pkg=False)
                    pth_event_log.log_event("app", "launch", "android", kind="android", pkg=pkg, ok=True, fallback=True)
                    return True, "Elindítva"
                combined_err = f"{err2 or ''}\n{out2 or ''}\n{combined_err}".strip()
                broken = _is_session_broken_error(combined_err)
        lines = [ln.strip() for ln in combined_err.splitlines() if ln.strip()]
        last_err = next(
            (ln for ln in lines if any(k in ln.lower() for k in ("dead_object", "exception", "error:"))),
            lines[-1] if lines else "ismeretlen hiba",
        )
        raw_log_err = combined_err if combined_err else last_err
        log_err = pth_event_log.sanitize_log_text(raw_log_err)[:400]
        # Ha a hiba NEM törött munkamenetre utal, előbb 1,5 mp múlva egy sima újrapróbálás;
        # a teljes Waydroid munkamenet-újraindítás csak broken esetén vagy a második hiba után fut (max. 1×).
        if use_helper and not retried_session and not _is_missing_pkg_error(combined_err):
            if not broken and not simple_retried:
                simple_retried = True
                time.sleep(1.5)
                if i + 1 >= attempts:
                    attempts = i + 2
                i += 1
                continue
            retried_session = True
            pth_event_log.log_event(
                "android", "session_recover", "android",
                pkg=pkg, msg=log_err, broken=bool(broken),
            )
            if on_progress:
                on_progress("Android újraindítása…")
            with SessionLock(wait_s=15) as lk:
                # Ha a hiba óta egy másik indítás már újraindította az Androidot, nem állítjuk le megint
                if lk.ok and _LAST_SESSION_STOP_TS < tried_at:
                    _stop_session_locked()
            ok_r, msg_r = start_session_and_wait(timeout=timeout, on_progress=on_progress)
            if not ok_r:
                remove_open_package(pkg)
                return False, msg_r
            if superseded is not None and superseded():
                remove_open_package(pkg)
                return False, ""
            if on_progress:
                on_progress("Alkalmazás megnyitása…")
            i = 0
            attempts = 2
            continue
        i += 1
        if i < attempts:
            time.sleep(1.5)
    remove_open_package(pkg)
    pth_event_log.log_event(
        "app", "launch_err", "android", kind="android", pkg=pkg, ok=False,
        msg=log_err or pth_event_log.sanitize_log_text(last_err)[:400],
    )
    if _is_missing_pkg_error(last_err):
        return False, f"Az alkalmazás nem található az Androidban ({pkg})"
    return False, f"Nem sikerült elindítani ({pkg}): {last_err[:80]}"


def stop_session(clear_net_flag=True):
    with SessionLock(wait_s=30) as lk:
        if not lk.ok:
            return False, "Az Android épp indul – próbáld újra később"
        return _stop_session_locked(clear_net_flag=clear_net_flag)


_LAST_SESSION_STOP_TS = 0.0


def _stop_session_locked(clear_net_flag=True):
    global _LAST_SESSION_STOP_TS
    # Fagyasztott (vagy épp nem válaszoló) konténernél előbb ébresztés, különben a stop beragad
    if detailed_status() in ("frozen", "unknown"):
        unfreeze()
    pth_event_log.log_event("android", "session_stop", "android")
    rc, out, err = _run(["waydroid", "session", "stop"], 15)
    if rc == 0:
        _LAST_SESSION_STOP_TS = time.monotonic()
        _clear_session_tuned()
        if clear_net_flag:
            try:
                os.remove(_net_restart_flag_path())
            except OSError:
                pass
        if not os.environ.get("PTH_TEST") and os.path.isfile(ROOT_HELPER):
            _run(["sudo", "-n", ROOT_HELPER, "android-umount"], 5)
        return True, "Android leállítva"
    lines = (err or out).strip().splitlines()
    return False, (lines[-1] if lines else "Android leállítási hiba")


def list_installed_apps(home_dir=None, query_waydroid=False):
    """Telepített Android alkalmazások listája (.desktop + ikonok + opcionális waydroid app list).

    Visszaadja: [{"package": str, "name": str, "icon": str, "no_display": bool}, ...]
    """
    home = home_dir or _user_home()
    apps_dir = os.path.join(home, ".local/share/applications")
    icons_dir = os.path.join(home, ".local/share/waydroid/data/icons")
    found = {}

    if os.path.isdir(apps_dir):
        try:
            names = sorted(os.listdir(apps_dir))
        except OSError:
            names = []
        for fn in names:
            if not (fn.startswith("waydroid.") and fn.endswith(".desktop") and fn.count(".") > 1):
                continue
            pkg = fn[len("waydroid."):-len(".desktop")]
            name, icon, no_disp = pkg, "", False
            try:
                with open(os.path.join(apps_dir, fn), encoding="utf-8", errors="replace") as f:
                    in_entry = False
                    for ln in f:
                        s = ln.strip()
                        if s.startswith("["):
                            in_entry = (s == "[Desktop Entry]")
                            continue
                        if not in_entry or "=" not in s:
                            continue
                        k, v = s.split("=", 1)
                        k, v = k.strip(), v.strip()
                        if k == "Name" and v:
                            name = v
                        elif k == "Icon" and v:
                            icon = v
                        elif k == "NoDisplay" and v.lower() == "true":
                            no_disp = True
            except OSError:
                continue
            if not icon or not os.path.isfile(icon):
                cand = os.path.join(icons_dir, f"{pkg}.png")
                icon = cand if os.path.isfile(cand) else ""
            found[pkg] = {
                "package": pkg,
                "name": display_name_for(pkg, name),
                "icon": icon,
                "no_display": no_disp,
            }

    if query_waydroid and detailed_status() == "running":
        rc, out, _ = _run(["waydroid", "app", "list"], 8)
        if rc == 0 and out:
            cur_name = None
            for ln in out.splitlines():
                s = ln.strip()
                if s.startswith("Name:"):
                    cur_name = s.split(":", 1)[1].strip()
                elif s.startswith("packageName:"):
                    pkg = s.split(":", 1)[1].strip()
                    if pkg:
                        cand = os.path.join(icons_dir, f"{pkg}.png")
                        prev = found.get(pkg) or {}
                        icon = prev.get("icon") or (cand if os.path.isfile(cand) else "")
                        found[pkg] = {
                            "package": pkg,
                            "name": display_name_for(pkg, cur_name or prev.get("name") or pkg),
                            "icon": icon,
                            "no_display": prev.get("no_display", False),
                        }
                    cur_name = None

    return sorted(found.values(), key=lambda x: x["name"].lower())


def tune_plan(settings_path=None):
    """Visszaadja (disable_list, keep_enabled_list) párost a settings.json alapján."""
    keep = set()
    if settings_path and os.path.isfile(settings_path):
        try:
            with open(settings_path, encoding="utf-8") as f:
                data = json.load(f)
            raw = (data.get("android") or {}).get("keep_enabled_apps") or []
            if isinstance(raw, list):
                keep = {
                    str(p).strip() for p in raw
                    if isinstance(p, str) and valid_package(p)
                }
        except (OSError, ValueError):
            pass
    to_disable = [pkg for pkg, _lbl in DEFAULT_DISABLED_APPS if pkg not in keep]
    return to_disable, sorted(keep)


def _set_desktop_nodisplay(path, hidden):
    """Beállítja a NoDisplay=true/false értéket egy waydroid.*.desktop fájl [Desktop Entry] részében."""
    if not os.path.isfile(path) or os.path.islink(path):
        return False
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return False
    want_line = "NoDisplay=true" if hidden else "NoDisplay=false"
    out = []
    in_entry = False
    entry_end_idx = None
    seen = False
    changed = False
    for ln in lines:
        s = ln.strip()
        if s.startswith("["):
            if in_entry and not seen and entry_end_idx is None:
                entry_end_idx = len(out)
            in_entry = (s == "[Desktop Entry]")
            out.append(ln)
            continue
        if in_entry and s.startswith("NoDisplay="):
            if not seen:
                out.append(want_line)
                if s != want_line:
                    changed = True
                seen = True
            else:
                changed = True
            continue
        out.append(ln)
    if not seen:
        if entry_end_idx is None:
            entry_end_idx = len(out)
        out.insert(entry_end_idx, want_line)
        changed = True
    if not changed:
        return False
    try:
        _atomic_write(path, "\n".join(out) + "\n")
        return True
    except OSError:
        return False


def sync_desktop_visibility(home_dir=None, settings_path=None):
    """Összehangolja a ~/.local/share/applications/waydroid.*.desktop NoDisplay jelzőit:
    a letiltott / belső appokat elrejti, a Play Áruházat, Beállításokat, Fájlokat és a
    visszakapcsolt appokat láthatóvá teszi. Visszaadja a módosított fájlok számát."""
    home = home_dir or _user_home()
    apps_dir = os.path.join(home, ".local/share/applications")
    if not os.path.isdir(apps_dir):
        return 0
    to_disable, keep = tune_plan(settings_path or _settings_file(home_dir=home))
    dis_set = set(to_disable)
    keep_set = set(keep)
    core_set = set(CORE_LAUNCHER_PACKAGES)
    internal_set = set(HIDDEN_INTERNAL_PACKAGES)
    updated = 0
    try:
        names = sorted(os.listdir(apps_dir))
    except OSError:
        return 0
    for fn in names:
        if not (fn.startswith("waydroid.") and fn.endswith(".desktop") and fn.count(".") > 1):
            continue
        pkg = fn[len("waydroid."):-len(".desktop")]
        full = os.path.join(apps_dir, fn)
        if pkg in dis_set or pkg in internal_set:
            if _set_desktop_nodisplay(full, True):
                updated += 1
        elif pkg in core_set or pkg in keep_set:
            if _set_desktop_nodisplay(full, False):
                updated += 1
    return updated


LIBRARY_STATUS_FILE = "/var/lib/pi5-touch-home/android-library"


def _mountinfo_unescape(s):
    """A /proc/*/mountinfo oktális escape-jei (\\040 szóköz, \\011, \\012, \\134) – UTF-8 nevekkel is."""
    raw = s.encode("utf-8", "surrogateescape")
    out = bytearray()
    i = 0
    while i < len(raw):
        if raw[i:i + 1] == b"\\" and i + 3 < len(raw) and raw[i + 1:i + 4].isdigit():
            out.append(int(raw[i + 1:i + 4], 8) & 0xFF)
            i += 4
        else:
            out.append(raw[i])
            i += 1
    return out.decode("utf-8", "replace")


def library_mount_state(home_dir=None, mountinfo_path="/proc/self/mountinfo", status_path=None):
    """A ~/Könyvtár → Android Belső tárhely csatolás valódi állapota a mountinfo alapján.

    'idmap'  – UID-leképezett bind csatolás (Androidból írható),
    'plain'  – sima bind csatolás UID-leképezés nélkül (Androidból csak olvasható),
    'failed' – nincs csatolva, és a root segéd utolsó csatolási kísérlete nem sikerült,
    'none'   – nincs csatolva.
    """
    home = home_dir or _user_home()
    target = os.path.realpath(os.path.join(home, ".local/share/waydroid/data/media/0/Könyvtár"))
    found = None
    try:
        with open(mountinfo_path, encoding="utf-8", errors="surrogateescape") as f:
            for ln in f:
                left, sep, _fs = ln.rstrip("\n").partition(" - ")
                lp = left.split(" ")
                if not sep or len(lp) < 6:
                    continue
                if _mountinfo_unescape(lp[4]) != target:
                    continue
                mnt_opts = lp[5].split(",")
                if "idmapped" in mnt_opts:
                    found = "idmap"
                else:
                    found = "plain"
                # az utolsó (legfelső) csatolás számít
    except OSError:
        pass
    if found:
        return found
    try:
        with open(status_path or LIBRARY_STATUS_FILE, encoding="utf-8") as f:
            if f.read().split(" ", 1)[0].strip() == "failed":
                return "failed"
    except OSError:
        pass
    return "none"


def library_mount_active(home_dir=None):
    """Igaz, ha a ~/Könyvtár közös mappa csatolva van a Waydroid Belső tárhelyébe."""
    return library_mount_state(home_dir) in ("idmap", "plain")


def night_mode_for_settings(settings_path=None, home_dir=None):
    """Visszaadja az Android éjszakai mód elvárt értékét ('yes' | 'no') a közös témaforrásból."""
    sp = _settings_file(settings_path, home_dir)
    cfg = pth_settings.load(sp) if sp and os.path.isfile(sp) else {}
    try:
        import design as pth_design
        return "yes" if pth_design.resolve_current_theme(cfg) == "dark" else "no"
    except Exception:
        return "no"


def sync_night_mode(settings_path=None, home_dir=None):
    """Szinkronizálja a futó Android éjszakai módját a közös témaforrással."""
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER) or not is_installed():
        return True
    arg = night_mode_for_settings(settings_path=settings_path, home_dir=home_dir)
    rc, _, _ = _run(["sudo", "-n", ROOT_HELPER, "waydroid-night", arg], timeout=20)
    return rc == 0


def sync_media_volume():
    """Maximumra állítja a futó Android belső médiahangerejét (nem indít és nem ébreszt)."""
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER) or not is_installed():
        return True
    rc, _, _ = _run(["sudo", "-n", ROOT_HELPER, "waydroid-volume", "max"], timeout=20)
    return rc == 0


def sync_media_volume_async():
    """Háttérszálon maximumra állítja a futó Android belső médiahangerejét."""
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER) or not is_installed():
        return None
    t = threading.Thread(target=sync_media_volume, daemon=True)
    t.start()
    return t


def set_app_enabled(pkg, enabled):
    """Root segéden keresztül engedélyezi vagy tiltja a csomagot (ha fut az Android)."""
    pkg = str(pkg or "").strip()
    if not valid_package(pkg):
        return False
    if os.environ.get("PTH_TEST") or not os.path.isfile(ROOT_HELPER):
        return True
    sub = "android-app-enable" if enabled else "android-app-disable"
    rc, _, _ = _run(["sudo", "-n", ROOT_HELPER, sub, pkg], timeout=ROOT_LXC_TIMEOUT)
    return rc == 0


def _cli(argv):
    if len(argv) < 2:
        print(
            "Használat: android.py status | detailed-status | start [timeout] | stop | "
            "launch <pkg> [timeout] | close-active | close-app <pkg> | active-package | "
            "ensure-props [--density DPI] [--home DIR] | density-for W H | recommended-density [HOME] | font-scale [HOME] | "
            "disabled-list | tune-plan [SETTINGS] | night-mode [SETTINGS]",
            file=sys.stderr,
        )
        return 64
    cmd = argv[1]
    if cmd == "status":
        st = status()
        print(st)
        return 0 if st == "running" else 1
    if cmd == "detailed-status":
        st = detailed_status()
        print(st)
        return 0 if st in ("running", "frozen") else 1
    if cmd == "start":
        to = int(argv[2]) if len(argv) > 2 and argv[2].isdigit() else DEFAULT_TIMEOUT
        ok, msg = start_session_and_wait(timeout=to, on_progress=lambda m: print(m, flush=True))
        print(msg)
        return 0 if ok else 1
    if cmd == "stop":
        ok, msg = stop_session()
        print(msg)
        return 0 if ok else 1
    if cmd == "launch" and len(argv) >= 3:
        to = int(argv[3]) if len(argv) > 3 and argv[3].isdigit() else DEFAULT_TIMEOUT
        ok, msg = launch_app(argv[2], timeout=to, on_progress=lambda m: print(m, flush=True))
        print(msg)
        return 0 if ok else 1
    if cmd == "close-active":
        return 0 if close_active() else 1
    if cmd == "close-app" and len(argv) >= 3:
        return 0 if close_app(argv[2]) else 1
    if cmd == "active-package":
        pkg = active_android_package()
        if pkg:
            print(pkg)
            return 0
        return 1
    if cmd == "ensure-props":
        home = None
        density = None
        width = None
        height = None
        i = 2
        while i < len(argv):
            if argv[i] == "--home" and i + 1 < len(argv):
                home = argv[i + 1]
                i += 2
            elif argv[i] == "--density" and i + 1 < len(argv):
                try:
                    density = int(argv[i + 1])
                except ValueError:
                    return 64
                i += 2
            elif argv[i] == "--width" and i + 1 < len(argv):
                try:
                    width = int(argv[i + 1])
                except ValueError:
                    return 64
                i += 2
            elif argv[i] == "--height" and i + 1 < len(argv):
                try:
                    height = int(argv[i + 1])
                except ValueError:
                    return 64
                i += 2
            else:
                i += 1
        print("changed" if ensure_waydroid_props(density=density, home_dir=home, width=width, height=height) else "unchanged")
        return 0
    if cmd == "bars-px":
        home = argv[2] if len(argv) > 2 else None
        bh, dh = display_bars_px(home)
        print(f"{bh} {dh}")
        return 0
    if cmd == "display-dims":
        home = argv[2] if len(argv) > 2 else None
        sw, sh, _dh = window_dimensions(home)
        print(f"{sw} {sh}")
        return 0
    if cmd == "density-for" and len(argv) >= 4:
        try:
            print(density_for_window(int(argv[2]), int(argv[3])))
            return 0
        except ValueError:
            return 64
    if cmd == "font-scale":
        print(f"{recommended_font_scale(argv[2] if len(argv) > 2 else None):.2f}")
        return 0
    if cmd == "recommended-density":
        home = argv[2] if len(argv) > 2 else None
        print(recommended_density(home))
        return 0
    if cmd == "disabled-list":
        for pkg, lbl in DEFAULT_DISABLED_APPS:
            print(f"{pkg}\t{lbl}")
        return 0
    if cmd == "tune-plan":
        sp = argv[2] if len(argv) > 2 else os.path.join(_user_home(), ".config/pi5-touch-home/settings.json")
        dis, keep = tune_plan(sp)
        print(" ".join(dis))
        print(" ".join(keep))
        return 0
    if cmd == "night-mode":
        sp = argv[2] if len(argv) > 2 else None
        print(night_mode_for_settings(settings_path=sp))
        return 0
    if cmd == "sync-desktops":
        home, sp = None, None
        i = 2
        while i + 1 < len(argv):
            if argv[i] == "--home":
                home = argv[i + 1]
                i += 2
            elif argv[i] == "--settings":
                sp = argv[i + 1]
                i += 2
            else:
                return 64
        print(sync_desktop_visibility(home_dir=home, settings_path=sp))
        return 0
    if cmd == "ensure-desktops":
        home = argv[2] if len(argv) > 2 else None
        print(ensure_core_desktops(home_dir=home))
        return 0
    return 64


if __name__ == "__main__":
    sys.exit(_cli(sys.argv))
