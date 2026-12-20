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
[[ "$U" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] && [ "$U" != "root" ] || {
    echo "Érvénytelen felhasználónév: $U" >&2; exit 1
}
H="$(getent passwd "$U" | cut -d: -f6)"
[ -n "$H" ] && [[ "$H" = /* ]] && [ "$H" != "/" ] && [ ! -L "$H" ] && [ -d "$H" ] || {
    echo "Érvénytelen felhasználói mappa ($U): '${H:-<üres>}'" >&2; exit 1
}
H="$(realpath -e -- "$H")"
[ -n "$H" ] && [[ "$H" = /* ]] && [ "$H" != "/" ] && [ -d "$H" ] || {
    echo "Érvénytelen kanonikus felhasználói mappa ($U): '${H:-<üres>}'" >&2; exit 1
}
IMG=/etc/waydroid-extra/images
STATE=/var/lib/pi5-touch-home

if ! command -v waydroid >/dev/null 2>&1; then
    echo "!! A waydroid nincs telepítve. Előbb futtasd a telepítőt (hozzáadja a Waydroid trixie tárolót):"
    echo "   sudo bash ~/pi5-touch-home/setup.sh"
    exit 1
fi

PS="$(getconf PAGESIZE)"
if [ "$PS" != "4096" ]; then
    echo "!! A kernel lapmérete $PS – a Waydroidhoz 4096 (kernel=kernel8.img) kell, így nem fog elindulni."
    echo "   A setup.sh beállítja a kernel=kernel8.img sort, utána indítsd újra a Pi-t: sudo reboot"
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

echo "==> Kicsomagolás: $IMG (csak system.img és vendor.img)"
mkdir -p "$IMG"
# Python zipfile (nincs külön unzip csomag): csak a két képfájl, rögzített néven kerül ki
# (más fájl / útvonal a zip-ből nem), előtte szabad hely ellenőrzés; ideiglenes fájlba
# bontja ki, és csak sikeres, teljes kibontás után nevezi át a végleges névre.
python3 - "$IMG" "${SYS[0]}" system.img "${VEN[0]}" vendor.img <<'EOF'
import os, shutil, sys, zipfile
dest = sys.argv[1]
jobs = list(zip(sys.argv[2::2], sys.argv[3::2]))
plan, need = [], 0
for zpath, name in jobs:
    try:
        z = zipfile.ZipFile(zpath)
    except (OSError, zipfile.BadZipFile) as e:
        sys.exit("!! Hibás zip: %s (%s)" % (zpath, e))
    cands = [i for i in z.infolist() if not i.is_dir() and os.path.basename(i.filename) == name]
    if len(cands) != 1:
        sys.exit("!! A(z) %s nem pontosan egy %s fájlt tartalmaz (%d)" % (zpath, name, len(cands)))
    plan.append((z, cands[0], name))
    old = os.path.join(dest, name)
    need += cands[0].file_size - (os.path.getsize(old) if os.path.isfile(old) else 0)
free = shutil.disk_usage(dest).free
margin = 512 * 1024 * 1024
if free < need + margin:
    sys.exit("!! Nincs elég szabad hely a(z) %s alatt: kell kb. %.1f GB, szabad %.1f GB"
             % (dest, (need + margin) / 1e9, free / 1e9))
for z, info, name in plan:
    final = os.path.join(dest, name)
    tmp = final + ".pth-tmp"
    print("   %s (%.1f GB)" % (name, info.file_size / 1e9), flush=True)
    try:
        with z.open(info) as src, open(tmp, "wb") as out:
            shutil.copyfileobj(src, out, 8 * 1024 * 1024)
            out.flush()
            os.fsync(out.fileno())
        if os.path.getsize(tmp) != info.file_size:
            raise OSError("méreteltérés")
        os.replace(tmp, final)
    except (OSError, zipfile.BadZipFile, RuntimeError) as e:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        sys.exit("!! Kibontási hiba (%s): %s" % (name, e))
EOF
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
rm -f "$STATE/android-init-pending" "$STATE/waydroid-tuned"
sysctl -w net.ipv4.ip_forward=1 >/dev/null 2>&1 || true
install -d /etc/systemd/system/waydroid-container.service.d
cat > /etc/systemd/system/waydroid-container.service.d/10-pi5-touch-home.conf <<'EOF'
[Service]
Environment="PATH=/opt/pi5-touch-home/waydroid-bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
ExecStop=/bin/sh -c 'lxc-unfreeze -P /var/lib/waydroid/lxc -n waydroid >/dev/null 2>&1 || true'
EOF
chmod 644 /etc/systemd/system/waydroid-container.service.d/10-pi5-touch-home.conf
systemctl daemon-reload >/dev/null 2>&1 || true
if [ -x /opt/pi5-touch-home/pi5-touch-home-root ]; then
    SUDO_USER="$U" /opt/pi5-touch-home/pi5-touch-home-root android-tune "$U" || true
    runuser -u "$U" -- env HOME="$H" python3 /opt/pi5-touch-home/android.py ensure-desktops "$H" >/dev/null 2>&1 || true
else
    _AND_PY="$(cd "$(dirname "$0")" && pwd)/src/android.py"
    TARGET_DPI="$(runuser -u "$U" -- env HOME="$H" python3 "$_AND_PY" recommended-density "$H" 2>/dev/null || echo 175)"
    [[ "$TARGET_DPI" =~ ^[0-9]+$ ]] || TARGET_DPI=175
    python3 "$_AND_PY" ensure-props --density "$TARGET_DPI" >/dev/null 2>&1 || true
    runuser -u "$U" -- env HOME="$H" python3 "$_AND_PY" ensure-desktops "$H" >/dev/null 2>&1 || true
fi
# Ugyanaz a feltétel, mint a setup.sh-ban és a config.sh-ban: D-Bus aktiválásnál első
# használatkor indul (gyorsabb boot), különben marad a rendszerindításkori indulás.
if [ -f "${PTH_WAYDROID_DBUS_SVC:-/usr/share/dbus-1/system-services/id.waydro.Container.service}" ]; then
    if [ "$(systemctl is-enabled waydroid-container.service 2>/dev/null || true)" = enabled ]; then
        systemctl disable waydroid-container.service >/dev/null 2>&1 || true
        CHANGES_LIST="$STATE/disabled-units"
        if [ -f "$CHANGES_LIST" ]; then
            grep -qxF -- "disable waydroid-container.service" "$CHANGES_LIST" ||
                echo "disable waydroid-container.service" >> "$CHANGES_LIST"
        fi
    fi
    echo "  waydroid-container: első használatkor indul (D-Bus aktiválás, gyorsabb boot)"
else
    systemctl enable --now waydroid-container.service
fi

echo
echo "Kész. A zip fájlokat törölheted:  rm ~/lineage-*.zip"
echo "Az Android első indítása 1-2 percig is eltarthat."
