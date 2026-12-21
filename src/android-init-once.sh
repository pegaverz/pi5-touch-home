#!/bin/bash
# =====================================================================
#  Pi5 Touch Home – Egyszeri / gombra indítható Android (Waydroid) telepítő
#
#  Hálózatra vár, a src/android_setup.py segítségével (valódi haladás,
#  Range-folytatás, elakadás-figyelés, SHA-256 ellenőrzés, max. 3 próba)
#  letölti a GAPPS képfájlokat, elvégzi az android-tune és .desktop
#  beállítást. Megszakítás / hiba esetén nem törli magát vakon, így a
#  Beállítások › Android oldalon látható az ok és működik a Letöltés újra.
#  Törlés után (android-disabled jelző) magától nem indul újra.
# =====================================================================
set -uo pipefail

STATE="${PTH_STATE_DIR:-/var/lib/pi5-touch-home}"
APP="${PTH_APP_DIR:-/opt/pi5-touch-home}"
PENDING="$STATE/android-init-pending"
CANCEL="$STATE/android-init-cancel"
DISABLED="$STATE/android-disabled"
DELETING="$STATE/android-deleting"
STATUS="$STATE/android-init.status"
LOG="$STATE/android-init.log"
UNIT_FILE="${PTH_ANDROID_INIT_UNIT:-/etc/systemd/system/pi5-touch-home-android-init.service}"
MAX_TRIES="${PTH_ANDROID_INIT_TRIES:-3}"
NET_WAIT_SEC="${PTH_ANDROID_INIT_NET_WAIT:-90}"
WD_DIR="${PTH_WAYDROID_DIR:-/var/lib/waydroid}"
EX_DIR="${PTH_WAYDROID_EXTRA_IMAGES:-/etc/waydroid-extra/images}"
SETUP_LOCK="${PTH_ANDROID_SETUP_LOCK:-/run/pi5-touch-home-android-setup.lock}"

mkdir -p "$STATE"

log() {
    printf '[%s] %s\n' "$(date '+%F %T')" "$*" >> "$LOG"
}

write_status() {
    local st="$1" step="$2" err="$3" msg="$4"
    python3 - "$APP" "$STATUS" "$st" "$step" "$MAX_TRIES" "$err" "$msg" "$$" <<'PY' 2>/dev/null || true
import sys
sys.path.insert(0, sys.argv[1])
import android_setup
_, sp, st, step, mt, err, msg, pid_s = sys.argv[1:9]
android_setup.write_status(
    st, step=step, attempt=1, max_attempts=int(mt or 3),
    error_code=err, message=msg, status_path=sp, pid=int(pid_s or 0) or None,
)
PY
}

# shellcheck disable=SC2329  # trap EXIT hívja közvetve
on_unexpected_exit() {
    local rc=$?
    [ "$rc" -eq 0 ] && return 0
    if [ -f "$CANCEL" ] || [ -f "$DELETING" ] || [ -f "$DISABLED" ]; then
        return 0
    fi
    # Csak akkor írunk process_died hibát, ha az állapotfájl még futónak mutatja a folyamatot
    python3 - "$APP" "$STATUS" <<'PY' 2>/dev/null || true
import sys
sys.path.insert(0, sys.argv[1])
import android_setup
sp = sys.argv[2]
cur = android_setup.read_status(sp)
if isinstance(cur, dict) and cur.get("state") in ("waiting_net", "running", "stalled"):
    android_setup.write_status(
        "failed", step="", attempt=int(cur.get("attempt") or 1),
        max_attempts=int(cur.get("max_attempts") or 3),
        downloaded=int(cur.get("downloaded") or 0),
        total=int(cur.get("total") or 0),
        error_code="process_died",
        message="A letöltő folyamat váratlanul leállt",
        status_path=sp,
    )
PY
}

self_cleanup_success() {
    rm -f "$PENDING" "$CANCEL"
    if command -v systemctl >/dev/null 2>&1; then
        systemctl disable pi5-touch-home-android-init.service >/dev/null 2>&1 || true
    fi
    rm -f "$UNIT_FILE"
    if command -v systemctl >/dev/null 2>&1; then
        systemctl daemon-reload >/dev/null 2>&1 || true
    fi
}

android_images_present() {
    local d cfg_dir=""
    if [ -f "$WD_DIR/waydroid.cfg" ]; then
        cfg_dir="$(sed -n 's/^[[:space:]]*images_path[[:space:]]*=[[:space:]]*//p' \
            "$WD_DIR/waydroid.cfg" | tail -n1 | tr -d '\r' | sed 's/[[:space:]]*$//')"
    fi
    for d in "$cfg_dir" "$WD_DIR/images" "$EX_DIR" /usr/share/waydroid-extra/images; do
        if [ -n "$d" ] && [ -s "$d/system.img" ] && [ -s "$d/vendor.img" ]; then
            return 0
        fi
    done
    return 1
}

# Törlés után automatikusan soha nem indul újra (csak a gombra, amely törli a jelzőt)
if [ -f "$DISABLED" ] || [ -f "$DELETING" ]; then
    exit 0
fi

if [ ! -f "$PENDING" ]; then
    exit 0
fi

# Közös zár, hogy egyszerre ne fusson két letöltés vagy letöltés+törlés
if command -v flock >/dev/null 2>&1; then
    exec 8>>"$SETUP_LOCK"
    flock -n 8 || { log "Már fut egy Android-telepítő vagy -törlő művelet."; exit 75; }
fi
trap on_unexpected_exit EXIT

U="$(head -n1 "$PENDING" | tr -d '\r\n')"
if [[ ! "$U" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || [ "$U" = "root" ]; then
    log "HIBA: érvénytelen felhasználónév a jelzőfájlban: '$U'"
    write_status "failed" "" "invalid_user" "Érvénytelen felhasználónév"
    rm -f "$PENDING"
    exit 1
fi
H="$(getent passwd "$U" | cut -d: -f6)"
if [ -z "$H" ] || [ ! -d "$H" ]; then
    log "HIBA: nem található a felhasználó mappája ($U)"
    write_status "failed" "" "invalid_user" "Nem található a felhasználó mappája"
    rm -f "$PENDING"
    exit 1
fi

rm -f "$CANCEL"
log "Android-beállítás indítása ($U)"
write_status "waiting_net" "waiting_net" "" "Várakozás a hálózatra az Android letöltéséhez…"

PS="$(getconf PAGESIZE 2>/dev/null || echo 0)"
if [ "$PS" != "4096" ]; then
    log "HIBA: a futó kernel lapmérete $PS (4096 kell – kernel=kernel8.img)"
    write_status "failed" "" "wrong_pagesize" "Nem 4K-s kernel fut (lapméret: $PS)"
    rm -f "$PENDING"
    exit 1
fi

if ! command -v waydroid >/dev/null 2>&1; then
    log "HIBA: a waydroid parancs nem található"
    write_status "failed" "" "missing_waydroid" "A waydroid csomag hiányzik"
    rm -f "$PENDING"
    exit 1
fi

if ! android_images_present; then
    log "Várakozás a hálózatra (max ${NET_WAIT_SEC} mp)…"
    NET_OK=0
    DEADLINE=$(( $(date +%s) + NET_WAIT_SEC ))
    while [ "$(date +%s)" -le "$DEADLINE" ]; do
        if [ -f "$CANCEL" ] || [ -f "$DELETING" ]; then
            log "Megszakítva hálózatra várakozás közben."
            write_status "cancelled" "" "cancelled" "A letöltés megszakítva"
            rm -f "$PENDING"
            exit 0
        fi
        if getent hosts ota.waydro.id >/dev/null 2>&1; then
            NET_OK=1
            break
        fi
        sleep 3
    done
    if [ "$NET_OK" != 1 ]; then
        log "FIGYELEM: a hálózat ${NET_WAIT_SEC} mp alatt sem lett elérhető, próbálkozás indul"
    fi

    if [ ! -f "$APP/android_setup.py" ]; then
        log "HIBA: hiányzik az $APP/android_setup.py"
        write_status "failed" "" "server_error" "Hiányzik a letöltő modul"
        rm -f "$PENDING"
        exit 1
    fi

    DL_ERR="$(PTH_STATE_DIR="$STATE" \
    PTH_WAYDROID_DIR="$WD_DIR" \
    PTH_WAYDROID_EXTRA_IMAGES="$EX_DIR" \
    PTH_ANDROID_INIT_STATUS="$STATUS" \
    PTH_ANDROID_INIT_CANCEL="$CANCEL" \
    PTH_ANDROID_INIT_LOG="$LOG" \
    PTH_ANDROID_INIT_TRIES="$MAX_TRIES" \
    python3 "$APP/android_setup.py" download 2>&1)"
    DL_RC=$?
    [ -n "$DL_ERR" ] && log "$DL_ERR"
    if [ "$DL_RC" -eq 130 ] || [ -f "$CANCEL" ]; then
        log "Letöltés megszakítva a felhasználó kérésére."
        write_status "cancelled" "" "cancelled" "A letöltés megszakítva"
        rm -f "$PENDING"
        exit 0
    fi
    if [ "$DL_RC" -ne 0 ] || ! android_images_present; then
        log "HIBA: a letöltés nem sikerült (rc=$DL_RC)"
        rm -f "$PENDING"
        exit 1
    fi
fi

log "Android képfájlok megvannak, rendszerbeállítások alkalmazása…"
write_status "running" "configure" "" "Android rendszerbeállítások alkalmazása…"

# A saját letöltő (android_setup.py) csak a képfájlokat és a waydroid.cfg-t hozza létre;
# a konténer mappáit (rootfs, overlay, lxc/waydroid/config, waydroid_base.prop) a Waydroid
# saját segédfüggvényeivel hozzuk létre hálózat és újraletöltés nélkül.
if [ ! -d "$WD_DIR/rootfs" ] || [ ! -f "$WD_DIR/lxc/waydroid/config" ] || [ ! -f "$WD_DIR/waydroid_base.prop" ]; then
    log "Waydroid konténer-beállítások létrehozása (offline)…"
    python3 - "$WD_DIR" <<'PY' >> "$LOG" 2>&1
import os, sys, types
sys.path.insert(0, "/usr/lib/waydroid")
import tools
import tools.config
from tools import helpers
from tools.helpers import logging as tools_logging

wd = sys.argv[1]
tools.config.defaults["work"] = wd
args = types.SimpleNamespace(
    action="init",
    details_to_stdout=False,
    quiet=True,
    verbose=False,
    force=False,
    system_type="GAPPS",
    vendor_type="MAINLINE",
    images_path=os.path.join(wd, "images"),
    arch=helpers.arch.host(),
)
tools.prep_args(args)
args.work = wd
args.config = os.path.join(wd, "waydroid.cfg")
args.log = os.path.join(wd, "waydroid.log")
args.sudo_timer = False
tools_logging.init(args)
cfg = tools.config.load(args)
if "waydroid" in cfg:
    args.images_path = cfg["waydroid"].get("images_path", args.images_path)
    args.vendor_type = cfg["waydroid"].get("vendor_type", args.vendor_type)
    args.arch = cfg["waydroid"].get("arch", args.arch)
    args.system_ota = cfg["waydroid"].get("system_ota", "")
    args.vendor_ota = cfg["waydroid"].get("vendor_ota", "")
else:
    args.system_ota = ""
    args.vendor_ota = ""
for sub in ("rootfs", "overlay", "overlay/vendor", "overlay_rw", "overlay_rw/system", "overlay_rw/vendor"):
    os.makedirs(os.path.join(wd, sub), exist_ok=True)
helpers.drivers.probeAshmemDriver(args)
helpers.drivers.loadBinderNodes(args)
helpers.lxc.setup_host_perms(args)
helpers.lxc.set_lxc_config(args)
helpers.lxc.make_base_props(args)
print("Waydroid offline init OK")
PY
    CFG_RC=$?
    if [ "$CFG_RC" -ne 0 ] || [ ! -d "$WD_DIR/rootfs" ] || [ ! -f "$WD_DIR/lxc/waydroid/config" ] || [ ! -f "$WD_DIR/waydroid_base.prop" ]; then
        log "HIBA: Waydroid offline konténer-beállítás sikertelen (rc=$CFG_RC)"
        write_status "failed" "configure" "configure_failed" "A Waydroid rendszerbeállítás nem sikerült – koppints a Beállítás újra gombra"
        rm -f "$PENDING"
        exit 1
    fi
fi

date +%F > "$STATE/android"
chmod 644 "$STATE/android"
rm -f "$STATE/waydroid-tuned" "$DISABLED"

install -d /etc/sysctl.d /etc/systemd/system/waydroid-container.service.d
cat > /etc/sysctl.d/99-pi5-touch-home-waydroid.conf <<'EOF'
# Pi5 Touch Home: Waydroid NAT hálózat továbbítása
net.ipv4.ip_forward = 1
EOF
chmod 644 /etc/sysctl.d/99-pi5-touch-home-waydroid.conf
sysctl -p /etc/sysctl.d/99-pi5-touch-home-waydroid.conf >/dev/null 2>&1 || true

cat > /etc/systemd/system/waydroid-container.service.d/10-pi5-touch-home.conf <<'EOF'
[Service]
Environment="PATH=/opt/pi5-touch-home/waydroid-bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
ExecStop=/bin/sh -c 'lxc-unfreeze -P /var/lib/waydroid/lxc -n waydroid >/dev/null 2>&1 || true'
EOF
chmod 644 /etc/systemd/system/waydroid-container.service.d/10-pi5-touch-home.conf
systemctl daemon-reload >/dev/null 2>&1 || true

if [ -x "$APP/pi5-touch-home-root" ]; then
    SUDO_USER="$U" "$APP/pi5-touch-home-root" android-tune "$U" >> "$LOG" 2>&1 || true
fi
if [ -f "$APP/android.py" ]; then
    runuser -u "$U" -- env HOME="$H" python3 "$APP/android.py" ensure-desktops "$H" >> "$LOG" 2>&1 || true
fi

if [ -f /usr/share/dbus-1/system-services/id.waydro.Container.service ]; then
    systemctl disable waydroid-container.service >/dev/null 2>&1 || true
else
    systemctl enable waydroid-container.service >/dev/null 2>&1 || true
fi

log "Android-beállítás sikeresen befejeződött."
write_status "done" "done" "" "Az Android készen áll"
self_cleanup_success
exit 0
