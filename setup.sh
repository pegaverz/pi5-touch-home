#!/bin/bash
# =====================================================================
#  Pi5 Touch Home – teljes telepítő (friss Ubuntu Serverre)
#  Alap: Ubuntu Server 64 bit (Pi 5), Pi Imagerrel írva (WiFi + SSH + felhasználó).
#
#  Futtatás (a Pi-n, SSH-n keresztül):
#     sudo bash ~/pi5-touch-home/setup.sh [--non-official-psu] [--with-desktop]
#
#  Mit csinál:
#   - packages.txt csomagjainak telepítése (labwc, greetd, waybar, stb.; --with-desktop: + GNOME)
#   - Chromium (snap) és Waydroid (Android, opcionális)
#   - Pi5 Touch Home felület beállítása (config.sh)
#   - automatikus belépés (greetd), NetworkManager, Bluetooth, SSH
#  Többször is lefuttatható (idempotens).
# =====================================================================
set -euo pipefail

[ "$EUID" -eq 0 ] || { echo "Így futtasd: sudo bash $0"; exit 1; }
U="${SUDO_USER:?Futtasd sudo-val a saját felhasználóddal}"
SRC="$(cd "$(dirname "$0")" && pwd)"
export DEBIAN_FRONTEND=noninteractive

NON_OFFICIAL_PSU=0
WITH_DESKTOP=0
for arg in "$@"; do
    case "$arg" in
        --non-official-psu) NON_OFFICIAL_PSU=1 ;;
        --with-desktop) WITH_DESKTOP=1 ;;
        -h|--help)
            echo "Használat: sudo bash $0 [--non-official-psu] [--with-desktop]"
            echo "  --non-official-psu  beírja az usb_max_current_enable=1 sort a config.txt-be"
            echo "  --with-desktop      telepíti a GNOME asztali környezetet is (ubuntu-desktop-minimal)"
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
# Friss image első indítása után a cloud-init (felhasználó, WiFi) és az unattended-upgrades
# még futhat, és fogja a dpkg zárat: megvárjuk, különben az apt-get azonnal elbukna.
if command -v cloud-init >/dev/null 2>&1; then
    echo "  cloud-init befejezésére várás (legfeljebb 15 perc)…"
    timeout 900 cloud-init status --wait >/dev/null 2>&1 || true
fi
APT_LOCK_WAIT=(-o DPkg::Lock::Timeout=900)
if ! apt-get "${APT_LOCK_WAIT[@]}" update; then
    echo "!! HIBA: a csomaglista frissítése sikertelen – ellenőrizd a hálózatot." >&2
    exit 1
fi
if ! apt-get "${APT_LOCK_WAIT[@]}" -y full-upgrade; then
    echo "!! HIBA: a teljes rendszerfrissítés sikertelen." >&2
    exit 1
fi
timedatectl set-timezone Europe/Budapest || true

# ---------------------------------------------------------------------
log "2/8 Csomagok telepítése (packages.txt)"
[ -f "$SRC/packages.txt" ] || { echo "!! Hiányzik: $SRC/packages.txt" >&2; exit 1; }
PKGS="$(awk '{sub(/#.*/, ""); if ($1 != "") print $1}' "$SRC/packages.txt")"
EXTRA_APT=""
if [ "$WITH_DESKTOP" = 1 ]; then
    PKGS="$PKGS ubuntu-desktop-minimal"
elif ! dpkg -s xdg-desktop-portal-gnome >/dev/null 2>&1; then
    # A nautilus ajánlja az xdg-desktop-portal-gnome csomagot, ami behúzná a gnome-shell/gdm3-at.
    EXTRA_APT="xdg-desktop-portal-gnome-"
fi
# shellcheck disable=SC2086  # szándékos szóbontás: a csomaglista elemei külön argumentumok
if ! apt-get "${APT_LOCK_WAIT[@]}" -y install $PKGS $EXTRA_APT; then
    echo "!! HIBA: a packages.txt csomagjainak telepítése sikertelen – a telepítés megállt." >&2
    exit 1
fi

log "3/8 Chromium"
# Friss image-en a snapd első indításkori „seed” folyamata még tarthat
timeout 600 snap wait system seed.loaded >/dev/null 2>&1 || true
snap list chromium >/dev/null 2>&1 || snap install chromium

# ---------------------------------------------------------------------
log "4/8 Érintőfelület beállítása (config.sh)"
# Külön fájlban, hogy önmagában is bármikor újrafuttatható legyen:
#   sudo bash ~/pi5-touch-home/config.sh
bash "$SRC/config.sh"

# Képernyő nem alhat el (érintésre sok kijelző nem ébred)
CMDLINE=/boot/firmware/cmdline.txt
if [ -f "$CMDLINE" ]; then
    # mentéssel, ideiglenes fájlba, ellenőrzés után atomi cserével (egysoros fájlt vár)
    python3 "$FWCFG" cmdline-add "$CMDLINE" consoleblank=0 >/dev/null ||
        warn "A cmdline.txt nem módosult (consoleblank=0) – az eredeti változatlan"
fi
for t in sleep.target suspend.target hibernate.target hybrid-sleep.target; do
    if [ "$(systemctl is-enabled "$t" 2>/dev/null)" != masked ]; then
        systemctl mask "$t" && record_change "mask $t"
    fi
done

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
# --force: a display-manager.service alias már a gdm3-ra mutathat (sima enable ilyenkor elbukik).
# A /etc/X11/default-display-manager és a debconf alapérték is a greetd legyen, különben egy
# későbbi gdm3-frissítés postinst-je visszaírja az aliast. (A config.sh a dm-guard apt-hookot is
# telepíti, és újra ellenőrzi ugyanezt.)
systemctl enable --force greetd
install -d -m 755 /etc/X11
printf '%s\n' /usr/sbin/greetd > /etc/X11/default-display-manager
GREETD_DC="$(debconf-show greetd 2>/dev/null || true)"
if grep -q 'greetd/daemon_name' <<< "$GREETD_DC"; then
    echo "greetd shared/default-x-display-manager select greetd" | debconf-set-selections || true
fi
systemctl set-default graphical.target
# Közös ellenőrzés a root segéddel (ugyanaz a logika, mint az apt-hookban és a config.sh-ban):
# alias, default-display-manager, debconf; az eredmény a display-manager.log-ba is bekerül
DM_OK=1
DM_RES="$(/opt/pi5-touch-home/pi5-touch-home-root dm-guard setup 2>&1)" || DM_OK=0
case "$DM_RES" in
    ok|restored:*) ;;
    *) DM_OK=0 ;;
esac
[ "$DM_OK" = 1 ] || warn "A greetd display manager beállítása nem ellenőrizhető: $DM_RES"
# A gdm3 csak a greetd sikeres beállítása után kapcsol ki (különben félbeszakadt
# telepítésnél nem maradna grafikus belépő)
if [ "$DM_OK" = 1 ] && grep -qF '/opt/pi5-touch-home/start-session' /etc/greetd/config.toml &&
   [ "$(systemctl is-enabled greetd 2>/dev/null)" = enabled ]; then
    if systemctl cat gdm3.service >/dev/null 2>&1; then
        systemctl disable gdm3 2>/dev/null || true
    fi
else
    if systemctl cat gdm3.service >/dev/null 2>&1; then
        warn "A greetd beállítása nem ellenőrizhető – a gdm3 bekapcsolva marad"
    fi
fi

# ---------------------------------------------------------------------
log "6/8 WiFi átadása a NetworkManagernek (újraindítás után él)"
# A netplan a fájlokat ábécérendben fésüli össze, a későbbi felülír: a 90- előtag miatt a
# Pi Imager / cloud-init 50-cloud-init.yaml fájlja után jön, így a globális renderer a
# NetworkManager lesz (a 01- előtagot a 50-cloud-init.yaml felülírhatta). A WiFi
# hozzáférési adatai a 50-cloud-init.yaml-ban maradnak – azt nem töröljük.
NP_NEW=/etc/netplan/90-pi5-touch-home-network-manager.yaml
NP_OLD=/etc/netplan/01-network-manager-all.yaml
printf 'network:\n  version: 2\n  renderer: NetworkManager\n' > "$NP_NEW.tmp"
chmod 600 "$NP_NEW.tmp"
mv -f "$NP_NEW.tmp" "$NP_NEW"
NP_OLD_SAVED=""
if [ -f "$NP_OLD" ] && [ "$(tr -d '[:space:]' < "$NP_OLD")" = "network:version:2renderer:NetworkManager" ]; then
    mv -f "$NP_OLD" "$NP_OLD.pi5-touch-home-old"; NP_OLD_SAVED=1   # a korábbi saját fájl
fi
chmod 600 /etc/netplan/*.yaml
if ! netplan generate; then
    warn "A netplan beállítás hibás – visszaállítás, a hálózat a régi módon marad"
    rm -f "$NP_NEW"
    [ -z "$NP_OLD_SAVED" ] || mv -f "$NP_OLD.pi5-touch-home-old" "$NP_OLD"
    netplan generate || true
else
    rm -f "$NP_OLD.pi5-touch-home-old"
    if grep -lE '^[[:space:]]+renderer:[[:space:]]*networkd' /etc/netplan/*.yaml 2>/dev/null | grep -qv "$NP_NEW"; then
        warn "Egy másik netplan fájl eszközszinten networkd-t ír elő (renderer: networkd) – az az eszköz"
        warn "a networkd-nél marad. Ellenőrizd: sudo grep -n renderer /etc/netplan/*.yaml"
    fi
fi
mkdir -p /etc/cloud/cloud.cfg.d
echo 'network: {config: disabled}' > /etc/cloud/cloud.cfg.d/99-disable-network-config.cfg.tmp
mv -f /etc/cloud/cloud.cfg.d/99-disable-network-config.cfg.tmp /etc/cloud/cloud.cfg.d/99-disable-network-config.cfg
if [ "$(systemctl is-enabled systemd-networkd-wait-online.service 2>/dev/null)" = enabled ]; then
    systemctl disable systemd-networkd-wait-online.service 2>/dev/null &&
        record_change "disable systemd-networkd-wait-online.service"
fi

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
# Csak az Ubuntu tárolóból (universe); külső „curl | bash” telepítő nem fut rootként.
WAYDROID_OK=1
if ! dpkg -s waydroid >/dev/null 2>&1; then
    if ! apt-get "${APT_LOCK_WAIT[@]}" -y install waydroid; then
        WAYDROID_OK=0
        warn "A waydroid csomag nem telepíthető az Ubuntu tárolóból (universe bekapcsolva?)."
        warn "Az Android kimarad; később: sudo apt install waydroid && sudo bash $SRC/android.sh"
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
if [ "$WAYDROID_OK" = 1 ] && ! android_images_present; then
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
    # Ugyanaz a feltétel, mint a config.sh-ban: D-Bus aktiválásnál első használatkor indul
    # (gyorsabb boot), különben marad a rendszerindításkori indulás.
    if [ -f /usr/share/dbus-1/system-services/id.waydro.Container.service ]; then
        if [ "$(systemctl is-enabled waydroid-container 2>/dev/null)" = enabled ]; then
            systemctl disable waydroid-container 2>/dev/null &&
                record_change "disable waydroid-container.service"
        fi
    else
        systemctl enable waydroid-container
    fi
else
    rm -f /var/lib/pi5-touch-home/android
    if [ "$(systemctl is-enabled waydroid-container 2>/dev/null)" = enabled ]; then
        systemctl disable --now waydroid-container 2>/dev/null &&
            record_change "disable waydroid-container.service"
    fi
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
