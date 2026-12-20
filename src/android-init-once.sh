#!/bin/bash
# =====================================================================
#  Pi5 Touch Home – Egyszeri Android (Waydroid) befejező szolgáltatás
#
#  Akkor fut le (egyszer, újraindítás után), ha a setup.sh még 16K-s
#  kernellel futott és a kernel=kernel8.img csak az újraindítással lépett
#  életbe. Hálózatra vár, legfeljebb 3 próbálkozással letölti a GAPPS
#  képfájlokat (waydroid init -s GAPPS), elvégzi az android-tune és
#  .desktop beállítást, majd eltávolítja saját magát.
# =====================================================================
set -uo pipefail

STATE="${PTH_STATE_DIR:-/var/lib/pi5-touch-home}"
APP="${PTH_APP_DIR:-/opt/pi5-touch-home}"
PENDING="$STATE/android-init-pending"
STATUS="$STATE/android-init.status"
LOG="$STATE/android-init.log"
UNIT_FILE="${PTH_ANDROID_INIT_UNIT:-/etc/systemd/system/pi5-touch-home-android-init.service}"
MAX_TRIES="${PTH_ANDROID_INIT_TRIES:-3}"
RETRY_SLEEP="${PTH_ANDROID_INIT_RETRY_SLEEP:-15}"
NET_WAIT_SEC="${PTH_ANDROID_INIT_NET_WAIT:-90}"

mkdir -p "$STATE"

log() {
    printf '[%s] %s\n' "$(date '+%F %T')" "$*" >> "$LOG"
}

write_status() {
    local st="$1" attempt="$2" msg="$3"
    python3 - "$STATUS" "$st" "$attempt" "$msg" <<'PY' 2>/dev/null || true
import json, os, sys, time
path, st, attempt, msg = sys.argv[1:5]
data = {"state": st, "attempt": attempt, "message": msg, "ts": int(time.time())}
tmp = path + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False)
    f.write("\n")
os.chmod(tmp, 0o644)
os.replace(tmp, path)
PY
}

self_cleanup() {
    rm -f "$PENDING"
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
    if [ -f /var/lib/waydroid/waydroid.cfg ]; then
        cfg_dir="$(sed -n 's/^[[:space:]]*images_path[[:space:]]*=[[:space:]]*//p' \
            /var/lib/waydroid/waydroid.cfg | tail -n1 | tr -d '\r' | sed 's/[[:space:]]*$//')"
    fi
    for d in "$cfg_dir" /var/lib/waydroid/images /etc/waydroid-extra/images /usr/share/waydroid-extra/images; do
        if [ -n "$d" ] && [ -s "$d/system.img" ] && [ -s "$d/vendor.img" ]; then
            return 0
        fi
    done
    return 1
}

if [ ! -f "$PENDING" ]; then
    exit 0
fi

U="$(head -n1 "$PENDING" | tr -d '\r\n')"
if [[ ! "$U" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || [ "$U" = "root" ]; then
    log "HIBA: érvénytelen felhasználónév a jelzőfájlban: '$U'"
    write_status "failed" "0/$MAX_TRIES" "Érvénytelen felhasználónév"
    self_cleanup
    exit 1
fi
H="$(getent passwd "$U" | cut -d: -f6)"
if [ -z "$H" ] || [ ! -d "$H" ]; then
    log "HIBA: nem található a felhasználó mappája ($U)"
    write_status "failed" "0/$MAX_TRIES" "Nem található a felhasználó mappája"
    self_cleanup
    exit 1
fi

log "Egyszeri Android-beállítás indítása ($U)"
write_status "running" "0/$MAX_TRIES" "Az Android előkészítése folyamatban…"

PS="$(getconf PAGESIZE 2>/dev/null || echo 0)"
if [ "$PS" != "4096" ]; then
    log "HIBA: a futó kernel lapmérete $PS (4096 kell – kernel=kernel8.img)"
    write_status "failed" "0/$MAX_TRIES" "Nem 4K-s kernel fut (lapméret: $PS)"
    self_cleanup
    exit 1
fi

if ! command -v waydroid >/dev/null 2>&1; then
    log "HIBA: a waydroid parancs nem található"
    write_status "failed" "0/$MAX_TRIES" "A waydroid csomag hiányzik"
    self_cleanup
    exit 1
fi

# Várakozás a hálózatra (a NetworkManager-wait-online gyors boot miatt ki van kapcsolva)
if ! android_images_present; then
    log "Várakozás a hálózatra (max ${NET_WAIT_SEC} mp)…"
    write_status "waiting_net" "0/$MAX_TRIES" "Várakozás a hálózatra az Android letöltéséhez…"
    NET_OK=0
    DEADLINE=$(( $(date +%s) + NET_WAIT_SEC ))
    while [ "$(date +%s)" -le "$DEADLINE" ]; do
        if getent hosts ota.waydro.id >/dev/null 2>&1; then
            NET_OK=1
            break
        fi
        sleep 3
    done
    if [ "$NET_OK" != 1 ]; then
        log "FIGYELEM: a hálózat ${NET_WAIT_SEC} mp alatt sem lett elérhető, próbálkozás indul"
    fi

    INIT_OK=0
    for try in $(seq 1 "$MAX_TRIES"); do
        log "waydroid init -s GAPPS ($try/$MAX_TRIES)…"
        write_status "running" "$try/$MAX_TRIES" "Android képfájlok letöltése ($try/$MAX_TRIES)…"
        if waydroid init -s GAPPS >> "$LOG" 2>&1 && android_images_present; then
            INIT_OK=1
            break
        fi
        log "Sikertelen próbálkozás ($try/$MAX_TRIES)"
        if [ "$try" -lt "$MAX_TRIES" ]; then
            sleep "$RETRY_SLEEP"
        fi
    done
    if [ "$INIT_OK" != 1 ]; then
        log "HIBA: a waydroid init $MAX_TRIES próbálkozás után sem sikerült"
        write_status "failed" "$MAX_TRIES/$MAX_TRIES" "Az Android letöltése sikertelen (napló: $LOG)"
        self_cleanup
        exit 1
    fi
fi

log "Android képfájlok megvannak, rendszerbeállítások alkalmazása…"
write_status "running" "$MAX_TRIES/$MAX_TRIES" "Android rendszerbeállítások alkalmazása…"

date +%F > "$STATE/android"
chmod 644 "$STATE/android"
rm -f "$STATE/waydroid-tuned"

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

log "Egyszeri Android-beállítás sikeresen befejeződött."
write_status "done" "$MAX_TRIES/$MAX_TRIES" "Az Android készen áll"
self_cleanup
exit 0
