#!/bin/bash
# =====================================================================
#  Pi5 Touch Home – teljes telepítő (friss Ubuntu Serverre)
#  Alap: Ubuntu Server 64 bit (Pi 5), Pi Imagerrel írva (WiFi + SSH + felhasználó).
#
#  Futtatás (a Pi-n, SSH-n keresztül):
#     sudo bash ~/pi5-touch-home/setup.sh [--non-official-psu]
#
#  Mit csinál:
#   - packages.txt csomagjainak telepítése (GNOME, labwc, greetd, waybar, stb.)
#   - Chromium (snap) és Waydroid (Android, opcionális)
#   - Pi5 Touch Home felület beállítása (config.sh)
#   - automatikus belépés (greetd), NetworkManager, Bluetooth, SSH
#  Többször is lefuttatható (idempotens).
# =====================================================================
set -euo pipefail

[ "$EUID" -eq 0 ] || { echo "Így futtasd: sudo bash $0"; exit 1; }
U="${SUDO_USER:?Futtasd sudo-val a saját felhasználóddal}"
H="$(getent passwd "$U" | cut -d: -f6)"
SRC="$(cd "$(dirname "$0")" && pwd)"
export DEBIAN_FRONTEND=noninteractive

NON_OFFICIAL_PSU=0
for arg in "$@"; do
    case "$arg" in
        --non-official-psu) NON_OFFICIAL_PSU=1 ;;
        -h|--help)
            echo "Használat: sudo bash $0 [--non-official-psu]"
            echo "  --non-official-psu  beírja az usb_max_current_enable=1 sort a config.txt-be"
            exit 0 ;;
        *) echo "Ismeretlen kapcsoló: $arg" >&2; exit 64 ;;
    esac
done

log() { echo -e "\n\e[1;32m==> $*\e[0m"; }
warn() { echo -e "\e[1;33m!!  $*\e[0m"; }

# ---------------------------------------------------------------------
# Hardver-ellenőrzés: kizárólag Raspberry Pi 5 támogatott.
MODEL_FILE="${PTH_MODEL_FILE:-/proc/device-tree/model}"
PI_MODEL=""
[ -r "$MODEL_FILE" ] && PI_MODEL="$(tr -d '\0\r\n' < "$MODEL_FILE" 2>/dev/null || true)"
case "$PI_MODEL" in
    *"Raspberry Pi 5"*)
        log "Hardver ellenőrizve: $PI_MODEL"
        ;;
    *)
        echo "HIBA: A Pi5 Touch Home kizárólag Raspberry Pi 5 számítógépen telepíthető." >&2
        if [ -n "$PI_MODEL" ]; then
            echo "Észlelt eszköz: $PI_MODEL" >&2
        else
            echo "Nem olvasható a modellfájl: $MODEL_FILE" >&2
        fi
        exit 1
        ;;
esac

# ---------------------------------------------------------------------
# A config.txt / cmdline.txt írása KIZÁRÓLAG a közös logikával (src/pth_fwcfg.py) történik:
# zár → ideiglenes fájl → ellenőrzés → mentés → atomi csere + sync. Az usb_max_current_enable=1
# sort SOHA nem töröljük (nem gyári / nem USB-PD tápnál enélkül a Pi 5 nem indul el).
FWCFG="$SRC/src/pth_fwcfg.py"
[ -f "$FWCFG" ] || { echo "!! Hiányzik: $FWCFG" >&2; exit 1; }
CFG=/boot/firmware/config.txt
if [ -f "$CFG" ]; then
    USB_ST="$(python3 "$FWCFG" usb-status "$CFG")"
    if [ "$USB_ST" = effective ]; then
        log "Nem gyári táp észlelve (usb_max_current_enable=1 jelen van és érvényes, megmarad)"
    elif [ "$NON_OFFICIAL_PSU" = 1 ]; then
        log "USB áramkorlát feloldása (usb_max_current_enable=1 az utolsó [all] részbe)"
        # Csak hozzáír, semmit nem töröl; hiba esetén az eredeti config.txt változatlan marad
        python3 "$FWCFG" ensure-usb "$CFG" >/dev/null ||
            { echo "!! A config.txt írása nem sikerült – az eredeti változatlan. Telepítés leállítva." >&2; exit 1; }
        [ "$(python3 "$FWCFG" usb-status "$CFG")" = effective ] ||
            { echo "!! Az usb_max_current_enable=1 nem érvényes a config.txt-ben – telepítés leállítva." >&2; exit 1; }
    elif [ "$USB_ST" = ineffective ]; then
        warn "Az usb_max_current_enable=1 szerepel a $CFG-ben, de Pi 5-ön NEM érvényes szekcióban ([pi4]/[cm4]…)."
        warn "Nem gyári tápnál futtasd újra: sudo bash $0 --non-official-psu"
    fi
fi

# A telepítő által kikapcsolt elemek listája (az uninstall csak ezeket állítja vissza)
CHANGES_LIST=/var/lib/pi5-touch-home/disabled-units
record_change() {
    install -d -m 755 /var/lib/pi5-touch-home
    [ -f "$CHANGES_LIST" ] ||
        echo "# Pi5 Touch Home: a telepítő által kikapcsolt / átírt elemek (az uninstall ezeket állítja vissza)" > "$CHANGES_LIST"
    grep -qxF -- "$1" "$CHANGES_LIST" || echo "$1" >> "$CHANGES_LIST"
}

# ---------------------------------------------------------------------
log "1/8 Rendszer frissítése"
apt-get update
apt-get -y full-upgrade
timedatectl set-timezone Europe/Budapest || true

# ---------------------------------------------------------------------
log "2/8 Csomagok telepítése (packages.txt)"
[ -f "$SRC/packages.txt" ] || { echo "!! Hiányzik: $SRC/packages.txt" >&2; exit 1; }
PKGS="$(awk '{sub(/#.*/, ""); if ($1 != "") print $1}' "$SRC/packages.txt")"
# shellcheck disable=SC2086
apt-get -y install $PKGS

log "3/8 Chromium"
snap list chromium >/dev/null 2>&1 || snap install chromium

# ---------------------------------------------------------------------
log "4/8 Érintőfelület beállítása (config.sh)"
# Külön fájlban, hogy önmagában is bármikor újrafuttatható legyen:
#   sudo bash ~/pi5-touch-home/config.sh
bash "$SRC/config.sh"

# Képernyő nem alhat el (érintésre sok kijelző nem ébred)
CMDLINE=/boot/firmware/cmdline.txt
if [ -f "$CMDLINE" ]; then
    grep -q 'consoleblank=0' "$CMDLINE" || sed -i '1 s/$/ consoleblank=0/' "$CMDLINE"
fi
systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target

# ---------------------------------------------------------------------
log "5/8 Automatikus bejelentkezés (greetd), GDM ki"
if grep -q '^\[initial_session\]' /etc/greetd/config.toml 2>/dev/null; then
    # Frissítjük, ha régi parancsra mutatott
    python3 - /etc/greetd/config.toml "$U" <<'EOF'
import re, sys
p, u = sys.argv[1], sys.argv[2]
txt = open(p, encoding="utf-8").read()
block = f'[initial_session]\ncommand = "/opt/pi5-touch-home/start-session"\nuser = "{u}"\n'
new = re.sub(r'(?ms)^\[initial_session\]\n.*?(?=^\[|\Z)', block, txt)
with open(p + ".tmp", "w", encoding="utf-8") as f:
    f.write(new)
import os
os.replace(p + ".tmp", p)
EOF
else
    cat >> /etc/greetd/config.toml <<EOF

[initial_session]
command = "/opt/pi5-touch-home/start-session"
user = "$U"
EOF
fi
systemctl disable gdm3 2>/dev/null || true
systemctl enable greetd
systemctl set-default graphical.target

# ---------------------------------------------------------------------
log "6/8 WiFi átadása a NetworkManagernek (újraindítás után él)"
cat > /etc/netplan/01-network-manager-all.yaml <<'EOF'
network:
  version: 2
  renderer: NetworkManager
EOF
chmod 600 /etc/netplan/*.yaml
mkdir -p /etc/cloud/cloud.cfg.d
echo 'network: {config: disabled}' > /etc/cloud/cloud.cfg.d/99-disable-network-config.cfg
netplan generate
systemctl disable systemd-networkd-wait-online.service 2>/dev/null || true

# ---------------------------------------------------------------------
log "7/8 Bluetooth, SSH"
systemctl enable bluetooth
systemctl enable ssh 2>/dev/null || systemctl enable ssh.socket || true

# ---------------------------------------------------------------------
log "8/8 Waydroid (Android – opcionális)"
PS="$(getconf PAGESIZE)"
if [ "$PS" != "4096" ]; then
    warn "A kernel lapmérete $PS – a Waydroidhoz 4096 kell. Az Android nem fog elindulni ezzel a kernellel."
fi
if ! dpkg -s waydroid >/dev/null 2>&1; then
    if ! apt-get -y install waydroid; then
        curl -fsSL https://repo.waydro.id | bash
        apt-get -y install waydroid
    fi
fi
# A waydroid-container csak telepített Android mellett fut (valódi system.img +
# vendor.img képfájlok alapján; a /var/lib/pi5-touch-home/android jelölő ehhez igazodik).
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
if ! android_images_present; then
    if ! waydroid init -s GAPPS; then
        warn "Waydroid init nem sikerült – később offline (sudo bash $SRC/android.sh) vagy a Waydroid telepítőjével"
    fi
fi
if android_images_present; then
    if [ ! -f /var/lib/pi5-touch-home/android ]; then
        install -d /var/lib/pi5-touch-home
        date +%F > /var/lib/pi5-touch-home/android
    fi
    rm -f /var/lib/pi5-touch-home/waydroid-tuned
    SUDO_USER="$U" /opt/pi5-touch-home/pi5-touch-home-root android-tune "$U" || true
    systemctl enable waydroid-container
else
    rm -f /var/lib/pi5-touch-home/android
    systemctl disable --now waydroid-container 2>/dev/null || true
fi

# ---------------------------------------------------------------------
IP="$(hostname -I | awk '{print $1}')"
HOST="$(hostname -s 2>/dev/null || hostname)"
echo
echo "================================================================"
echo " Kész! Indítsd újra:   sudo reboot"
echo
echo " Újraindítás után:"
echo "  - a kijelzőn a Pi5 Touch Home indul"
echo "  - SSH:  ssh $U@${IP:-$HOST.local}   (vagy ssh $U@$HOST.local)"
echo "  - VNC:  ssh -L 5900:localhost:5900 $U@${IP:-$HOST.local}"
echo "          majd VNC klienssel: localhost:5900"
echo "  - Ellenőrzés: pi5-touch-home-check"
echo "  - Beállítások: ~/.config/pi5-touch-home/settings.json"
echo "================================================================"
