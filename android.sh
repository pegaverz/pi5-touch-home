#!/bin/bash
# =====================================================================
#  Android (Waydroid) offline telepítése előre letöltött képfájlokból
#
#  1. Egy PC-n töltsd le ezt a kettőt (azonos dátum kell!):
#     https://sourceforge.net/projects/waydroid/files/images/system/lineage/waydroid_arm64/
#       -> lineage-20.0-<DATUM>-GAPPS-waydroid_arm64-system.zip
#     https://sourceforge.net/projects/waydroid/files/images/vendor/waydroid_arm64/
#       -> lineage-20.0-<DATUM>-MAINLINE-waydroid_arm64-vendor.zip
#  2. Másold át a két .zip-et a Pi saját mappájába (~):
#     scp lineage-*.zip <felhasznalo>@<gepnev>.local:~/
#  3. A Pi-n:  sudo bash ~/pi5-touch-home/android.sh
# =====================================================================
set -euo pipefail

[ "$EUID" -eq 0 ] || { echo "Így futtasd: sudo bash $0"; exit 1; }
U="${SUDO_USER:?Futtasd sudo-val a saját felhasználóddal}"
H="$(getent passwd "$U" | cut -d: -f6)"
IMG=/etc/waydroid-extra/images
STATE=/var/lib/pi5-touch-home

PS="$(getconf PAGESIZE)"
if [ "$PS" != "4096" ]; then
    echo "!! A kernel lapmérete $PS – a Waydroidhoz 4096 kell, így nem fog elindulni."
    exit 1
fi

shopt -s nullglob
SYS=("$H"/lineage-*-system.zip)
VEN=("$H"/lineage-*-vendor.zip)
if [ ${#SYS[@]} -ne 1 ] || [ ${#VEN[@]} -ne 1 ]; then
    echo "!! Pontosan egy *-system.zip és egy *-vendor.zip kell a(z) $H mappában."
    echo "   Most: system=${#SYS[@]}, vendor=${#VEN[@]}"
    exit 1
fi

command -v unzip >/dev/null || apt-get -y install unzip

echo "==> Kicsomagolás: $IMG"
mkdir -p "$IMG"
unzip -o "${SYS[0]}" -d "$IMG"
unzip -o "${VEN[0]}" -d "$IMG"
ls -lh "$IMG"
if [ ! -s "$IMG/system.img" ] || [ ! -s "$IMG/vendor.img" ]; then
    echo "!! A kicsomagolás után hiányzik a system.img vagy a vendor.img a(z) $IMG mappából."
    exit 1
fi

echo "==> Waydroid init (letöltés nélkül)"
systemctl stop waydroid-container 2>/dev/null || true
waydroid init -f
# Jelölő: Android telepítve (a config.sh a system.img + vendor.img képfájlokat is ellenőrzi)
install -d "$STATE"
date +%F > "$STATE/android"
rm -f "$STATE/waydroid-tuned"
if [ -x /opt/pi5-touch-home/pi5-touch-home-root ]; then
    SUDO_USER="$U" /opt/pi5-touch-home/pi5-touch-home-root android-tune "$U" || true
else
    python3 "$(cd "$(dirname "$0")" && pwd)/src/android.py" ensure-props --home "$H" >/dev/null 2>&1 || true
fi
systemctl enable --now waydroid-container

echo
echo "Kész. A zip fájlokat törölheted:  rm ~/lineage-*.zip"
echo "Az Android első indítása 1-2 percig is eltarthat."
