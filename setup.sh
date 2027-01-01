#!/bin/bash
# =====================================================================
#  Pi5 Touch Home – teljes telepítő (friss Raspberry Pi OS Lite 64-bitre)
#  Alap: Raspberry Pi OS Lite 64-bit (Debian 13 trixie), Pi 5, Pi Imagerrel
#        írva (WiFi + SSH + felhasználó).
#
#  Futtatás (a Pi-n, SSH-n keresztül):
#     sudo bash ~/pi5-touch-home/setup.sh [--non-official-psu]
#
#  Mit csinál:
#   - Platform-ellenőrzés (Raspberry Pi 5, Debian 13 / Raspberry Pi OS, 64-bit)
#   - Firmware biztonságos beállítása (kernel=kernel8.img, psi=1, cgroup memory,
#     consoleblank=0; usb_max_current_enable=1 soha nem törlődik)
#   - packages.txt csomagjainak telepítése (labwc, greetd, waybar, Chromium deb, stb.)
#   - Pi5 Touch Home felület beállítása (config.sh)
#   - Automatikus belépés (greetd), NetworkManager, Bluetooth, SSH
#   - Waydroid tároló (trixie) és Android csomag telepítése (opcionális)
#  Megszakítás után biztonságosan újrafuttatható (idempotens).
# =====================================================================
set -eEuo pipefail

[ "$EUID" -eq 0 ] || { echo "Így futtasd: sudo bash $0"; exit 1; }
U="${SUDO_USER:?Futtasd sudo-val a saját felhasználóddal}"
[[ "$U" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] && [ "$U" != "root" ] || {
    echo "Érvénytelen felhasználónév: $U" >&2; exit 1
}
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

SETUP_STEP="előkészítés"
SETUP_MASKED_UNITS=()
SETUP_CREATED_CLOUD_DISABLED=0
GREETD_CFG_TOUCHED=0
GREETD_CFG_EXISTED=0
GREETD_CFG="${PTH_GREETD_CFG:-/etc/greetd/config.toml}"
GREETD_CFG_BAK="${GREETD_CFG}.pth-bak"
CLOUD_DISABLED_FILE="${PTH_CLOUD_DISABLED:-/etc/cloud/cloud-init.disabled}"
WAYDROID_KEYRING="${PTH_WAYDROID_KEYRING:-/usr/share/keyrings/waydroid.gpg}"
WAYDROID_SOURCES="${PTH_WAYDROID_SOURCES:-/etc/apt/sources.list.d/waydroid.sources}"

log() { SETUP_STEP="$*"; echo -e "\n\e[1;32m==> $*\e[0m"; }
warn() { echo -e "\e[1;33m!!  $*\e[0m"; }

# Hálózati parancs újrapróbálása (3×), érthető magyar hibaüzenettel.
retry_net() {
    local desc="$1"
    shift
    local max=3 delay="${PTH_RETRY_DELAY:-5}" i=1 rc=1
    while [ "$i" -le "$max" ]; do
        if "$@"; then
            return 0
        else
            rc=$?
        fi
        if [ "$i" -lt "$max" ]; then
            warn "$desc sikertelen ($i/$max, kód: $rc) – újrapróbálás ${delay} mp múlva…"
            sleep "$delay"
        fi
        i=$((i + 1))
    done
    echo "!! HIBA: $desc $max próbálkozás után sem sikerült – ellenőrizd az internetkapcsolatot." >&2
    return "$rc"
}

# Félbeszakadt telepítés takarítása: csak a jelenlegi futás félkész lépéseit vonja vissza
# (a /boot/firmware/config.txt, cmdline.txt és az usb_max_current_enable=1 soha nem törlődik).
on_setup_err() {
    local line="$1" rc="$2" u
    trap - ERR
    set +e
    echo >&2
    echo "!! HIBA: a telepítés megszakadt ($SETUP_STEP, sor $line, kód $rc)." >&2
    rm -f "${GREETD_CFG}.tmp" \
          "${WAYDROID_KEYRING}.tmp" \
          "${WAYDROID_SOURCES}.tmp" 2>/dev/null
    if [ "$GREETD_CFG_TOUCHED" = 1 ]; then
        if [ "$GREETD_CFG_EXISTED" = 1 ] && [ -f "$GREETD_CFG_BAK" ]; then
            mv -f "$GREETD_CFG_BAK" "$GREETD_CFG" 2>/dev/null &&
                echo "   visszaállítva: $GREETD_CFG" >&2
        elif [ "$GREETD_CFG_EXISTED" = 0 ]; then
            rm -f "$GREETD_CFG" 2>/dev/null &&
                echo "   eltávolítva a félkész $GREETD_CFG" >&2
        fi
    fi
    if [ "${#SETUP_MASKED_UNITS[@]}" -gt 0 ]; then
        for u in "${SETUP_MASKED_UNITS[@]}"; do
            systemctl unmask "$u" >/dev/null 2>&1 || true
        done
        echo "   visszaállítva az ebben a futásban maszkolt alvás-célok: ${SETUP_MASKED_UNITS[*]}" >&2
    fi
    if [ "$SETUP_CREATED_CLOUD_DISABLED" = 1 ] && [ -f "$CLOUD_DISABLED_FILE" ]; then
        rm -f "$CLOUD_DISABLED_FILE" 2>/dev/null &&
            echo "   eltávolítva: $CLOUD_DISABLED_FILE" >&2
    fi
    echo "   A telepítés biztonságosan újrafuttatható: sudo bash $0" >&2
    exit "$rc"
}
trap 'on_setup_err "$LINENO" "$?"' ERR

# ---------------------------------------------------------------------
# Platform-ellenőrzés: Raspberry Pi 5 + Raspberry Pi OS / Debian 13 (trixie) + 64-bit.
# Nem támogatott rendszeren módosítás előtt egyértelmű üzenettel megáll.
check_target_platform() {
    local model_file="${PTH_MODEL_FILE:-/proc/device-tree/model}"
    local os_file="${PTH_OS_RELEASE:-/etc/os-release}"
    local arch="${PTH_ARCH:-$(uname -m)}"
    local pi_model="" os_id="" os_ver="" os_code="" os_pretty="" k v

    if [ -r "$model_file" ]; then
        pi_model="$(tr -d '\0\r\n' < "$model_file" 2>/dev/null || true)"
    fi
    case "$pi_model" in
        *"Raspberry Pi 5"*) ;;
        *)
            echo "HIBA: A Pi5 Touch Home kizárólag Raspberry Pi 5 számítógépen telepíthető." >&2
            if [ -n "$pi_model" ]; then
                echo "Észlelt eszköz: $pi_model" >&2
            else
                echo "Nem olvasható a modellfájl: $model_file" >&2
            fi
            return 1 ;;
    esac

    case "$arch" in
        aarch64|arm64) ;;
        *)
            echo "HIBA: A Pi5 Touch Home 64 bites (arm64 / aarch64) Raspberry Pi OS Lite rendszert igényel." >&2
            echo "Észlelt architektúra: ${arch:-ismeretlen}" >&2
            return 1 ;;
    esac

    if [ ! -r "$os_file" ]; then
        echo "HIBA: Nem olvasható a rendszer-azonosító fájl ($os_file)." >&2
        return 1
    fi
    while IFS='=' read -r k v; do
        v="${v%$'\r'}"
        v="${v#\"}"
        v="${v%\"}"
        v="${v#\'}"
        v="${v%\'}"
        case "$k" in
            ID) os_id="${v,,}" ;;
            VERSION_ID) os_ver="$v" ;;
            VERSION_CODENAME) os_code="${v,,}" ;;
            PRETTY_NAME) os_pretty="$v" ;;
        esac
    done < "$os_file"

    if [ "$os_id" = "ubuntu" ] || [[ "${os_pretty,,}" == *ubuntu* ]]; then
        echo "HIBA: A Pi5 Touch Home nem támogatja az Ubuntu rendszert." >&2
        echo "Észlelt rendszer: ${os_pretty:-Ubuntu}" >&2
        echo "Szükséges rendszer: Raspberry Pi OS Lite 64-bit (Debian 13 trixie)." >&2
        return 1
    fi

    if [ "$os_id" != "debian" ] || { [ "$os_ver" != "13" ] && [ "$os_code" != "trixie" ]; }; then
        echo "HIBA: A Pi5 Touch Home kizárólag Raspberry Pi OS Lite 64-bit (Debian 13 trixie) rendszeren támogatott." >&2
        echo "Észlelt rendszer: ${os_pretty:-ismeretlen} (ID=${os_id:-?}, VERSION_ID=${os_ver:-?}, codename=${os_code:-?})" >&2
        return 1
    fi

    log "Platform ellenőrizve: $pi_model, ${os_pretty:-Debian 13 (trixie)}, $arch"
    return 0
}
check_target_platform

# ---------------------------------------------------------------------
# A config.txt / cmdline.txt írása KIZÁRÓLAG a közös logikával (src/pth_fwcfg.py) történik:
# zár → ideiglenes fájl → ellenőrzés → mentés → atomi csere + sync.
# Az usb_max_current_enable=1 sort SOHA nem töröljük (nem gyári tápnál kötelező).
# A bootloader EEPROM-hoz a telepítő SOHA nem nyúl.
FWCFG="$SRC/src/pth_fwcfg.py"
[ -f "$FWCFG" ] || { echo "!! Hiányzik: $FWCFG" >&2; exit 1; }
CFG=/boot/firmware/config.txt
CMDLINE=/boot/firmware/cmdline.txt
if [ -f "$CFG" ]; then
    USB_ST="$(python3 "$FWCFG" usb-status "$CFG")"
    if [ "$USB_ST" = effective ]; then
        log "Nem gyári táp észlelve (usb_max_current_enable=1 jelen van és érvényes, megmarad)"
    elif [ "$NON_OFFICIAL_PSU" = 1 ]; then
        log "USB áramkorlát feloldása (usb_max_current_enable=1 az utolsó [all] részbe)"
        python3 "$FWCFG" ensure-usb "$CFG" >/dev/null ||
            { echo "!! A config.txt írása nem sikerült – az eredeti változatlan. Telepítés leállítva." >&2; exit 1; }
        [ "$(python3 "$FWCFG" usb-status "$CFG")" = effective ] ||
            { echo "!! Az usb_max_current_enable=1 nem érvényes a config.txt-ben – telepítés leállítva." >&2; exit 1; }
    elif [ "$USB_ST" = ineffective ]; then
        warn "Az usb_max_current_enable=1 szerepel a $CFG-ben, de Pi 5-ön NEM érvényes szekcióban ([pi4]/[cm4]…)."
        warn "Nem gyári tápnál futtasd újra: sudo bash $0 --non-official-psu"
    fi

    # 4K lapméretű kernel (kernel8.img) – szükséges az Androidhoz (Waydroid);
    # az usb_max_current_enable=1 a pth_fwcfg.py védelme miatt változatlan marad.
    CUR_KERNEL="$(python3 "$FWCFG" get "$CFG" kernel 2>/dev/null || true)"
    if [ "$CUR_KERNEL" != "kernel8.img" ]; then
        log "4K-s kernel beállítása az Androidhoz (kernel=kernel8.img)"
        python3 "$FWCFG" set "$CFG" kernel=kernel8.img >/dev/null ||
            { echo "!! A config.txt (kernel=kernel8.img) írása sikertelen – az eredeti változatlan." >&2; exit 1; }
    fi
fi

if [ -f "$CMDLINE" ]; then
    # psi=1 (Android lmkd), consoleblank=0 (kijelző nem alhat el),
    # cgroup_enable=memory + cgroup_memory=1 (a Pi OS alapból letiltja a memória-cgroupot)
    for tok in psi=1 consoleblank=0 cgroup_enable=memory cgroup_memory=1; do
        python3 "$FWCFG" cmdline-add "$CMDLINE" "$tok" >/dev/null ||
            warn "A cmdline.txt nem módosult ($tok) – az eredeti változatlan"
    done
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
log "1/7 Rendszer frissítése"
# Friss Pi Imager image első indítása után a cloud-init (felhasználó, WiFi) és az
# apt-daily-upgrade még futhat: megvárjuk, különben az apt-get azonnal elbukna.
if command -v cloud-init >/dev/null 2>&1; then
    echo "  cloud-init befejezésére várás (legfeljebb 15 perc)…"
    timeout 900 cloud-init status --wait >/dev/null 2>&1 || true
fi
APT_LOCK_WAIT=(-o DPkg::Lock::Timeout=900)
retry_net "Csomaglista frissítése (apt)" \
    apt-get "${APT_LOCK_WAIT[@]}" update
retry_net "Teljes rendszerfrissítés (apt)" \
    apt-get "${APT_LOCK_WAIT[@]}" -y full-upgrade
CUR_TZ="$(timedatectl show -p Timezone --value 2>/dev/null || true)"
if [ -z "$CUR_TZ" ] || [ "$CUR_TZ" = "UTC" ] || [ "$CUR_TZ" = "Etc/UTC" ]; then
    timedatectl set-timezone Europe/Budapest || true
fi

# ---------------------------------------------------------------------
log "2/7 Csomagok és Chromium (deb) telepítése (packages.txt)"
[ -f "$SRC/packages.txt" ] || { echo "!! Hiányzik: $SRC/packages.txt" >&2; exit 1; }
PKGS="$(awk '{sub(/#.*/, ""); if ($1 != "") print $1}' "$SRC/packages.txt")"
EXTRA_APT=""
if ! dpkg -s xdg-desktop-portal-gnome >/dev/null 2>&1; then
    # A nautilus ajánlja az xdg-desktop-portal-gnome csomagot, ami behúzná a gnome-shell/gdm3-at.
    EXTRA_APT="xdg-desktop-portal-gnome-"
fi
# Ami most még hiányzik, azt mi tesszük fel: feljegyezzük, mert a kivezetett csomagot csak ekkor veszi le a frissítő
pkg_installed() { [ "$(dpkg-query -W -f='${Status}' "$1" 2>/dev/null || true)" = "install ok installed" ]; }
NEW_PKGS=()
for p in $PKGS; do pkg_installed "$p" || NEW_PKGS+=("$p"); done
# shellcheck disable=SC2086  # szándékos szóbontás: a csomaglista elemei külön argumentumok
retry_net "Csomagok telepítése (packages.txt)" \
    apt-get "${APT_LOCK_WAIT[@]}" -y install $PKGS $EXTRA_APT
install -d -m 755 /var/lib/pi5-touch-home
for p in "${NEW_PKGS[@]}"; do
    pkg_installed "$p" && echo "$p" >> /var/lib/pi5-touch-home/installed-packages
done

# ---------------------------------------------------------------------
log "3/7 Érintőfelület beállítása (config.sh)"
# Külön fájlban, hogy önmagában is bármikor újrafuttatható legyen:
#   sudo bash ~/pi5-touch-home/config.sh
CLOUD_DISABLED_BEFORE=0
if [ -f "$CLOUD_DISABLED_FILE" ]; then
    CLOUD_DISABLED_BEFORE=1
fi
PTH_NO_REBOOT_HINT=1 bash "$SRC/config.sh"
if [ "$CLOUD_DISABLED_BEFORE" = 0 ] && [ -f "$CLOUD_DISABLED_FILE" ]; then
    SETUP_CREATED_CLOUD_DISABLED=1
fi

for t in sleep.target suspend.target hibernate.target hybrid-sleep.target; do
    if [ "$(systemctl is-enabled "$t" 2>/dev/null)" != masked ]; then
        systemctl mask "$t" && { SETUP_MASKED_UNITS+=("$t"); record_change "mask $t"; }
    fi
done

write_greetd_config() {
    local cfg="$1" user="$2"
    install -d -m 755 "$(dirname "$cfg")"
    python3 - "$cfg" "$user" <<'EOF'
import os, pwd, re, sys, tempfile

path, user = sys.argv[1], sys.argv[2]
txt = open(path, encoding="utf-8").read() if os.path.isfile(path) else ""

def _has_section(text, name):
    return bool(re.search(rf'(?m)^\[{re.escape(name)}\]\s*$', text))

def _greeter_user(fallback):
    for cand in ("_greetd", "greeter"):
        try:
            pwd.getpwnam(cand)
            return cand
        except KeyError:
            pass
    return fallback

def _agreety_cmd():
    for cand in ("/usr/sbin/agreety", "/usr/bin/agreety"):
        if os.path.exists(cand):
            return f"{cand} --cmd /bin/sh"
    return "/opt/pi5-touch-home/start-session"

prefix_parts = []
if not _has_section(txt, "terminal"):
    prefix_parts.append("[terminal]\nvt = 7\n")
if not _has_section(txt, "default_session"):
    prefix_parts.append(f'[default_session]\ncommand = "{_agreety_cmd()}"\nuser = "{_greeter_user(user)}"\n')

if prefix_parts:
    txt = "\n".join(prefix_parts) + ("\n" + txt.lstrip("\n") if txt.strip() else "")

block = f'[initial_session]\ncommand = "/opt/pi5-touch-home/start-session"\nuser = "{user}"\n'
if _has_section(txt, "initial_session"):
    new = re.sub(r'(?ms)^\[initial_session\]\s*\n.*?(?=^\[|\Z)', block, txt)
else:
    sep = "" if (not txt or txt.endswith("\n\n")) else ("\n" if txt.endswith("\n") else "\n\n")
    new = txt + sep + block

d = os.path.dirname(path) or "."
fd, tmp = tempfile.mkstemp(prefix=".config.toml.", suffix=".tmp", dir=d)
try:
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(new)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)
except BaseException:
    try:
        os.unlink(tmp)
    except OSError:
        pass
    raise
EOF
}

# ---------------------------------------------------------------------
log "4/7 Automatikus bejelentkezés (greetd)"
if [ -f "$GREETD_CFG" ]; then
    GREETD_CFG_EXISTED=1
    cp -p "$GREETD_CFG" "$GREETD_CFG_BAK"
fi
GREETD_CFG_TOUCHED=1
write_greetd_config "$GREETD_CFG" "$U"
# --force: ha egy másik display manager (pl. lightdm/gdm3) már lefoglalta a display-manager.service
# aliast, a sima enable elbukna. A /etc/X11/default-display-manager és a debconf is a greetd legyen.
systemctl enable --force greetd
install -d -m 755 /etc/X11
printf '%s\n' /usr/sbin/greetd > /etc/X11/default-display-manager
GREETD_DC="$(debconf-show greetd 2>/dev/null || true)"
if grep -q 'greetd/daemon_name' <<< "$GREETD_DC"; then
    echo "greetd shared/default-x-display-manager select greetd" | debconf-set-selections || true
fi
systemctl set-default graphical.target
DM_OK=1
DM_RES="$(/opt/pi5-touch-home/pi5-touch-home-root dm-guard setup 2>&1)" || DM_OK=0
case "$DM_RES" in
    ok|restored:*) ;;
    *) DM_OK=0 ;;
esac
[ "$DM_OK" = 1 ] || warn "A greetd display manager beállítása nem ellenőrizhető: $DM_RES"
if [ "$DM_OK" = 1 ] && grep -qF '/opt/pi5-touch-home/start-session' "$GREETD_CFG" &&
   [ "$(systemctl is-enabled greetd 2>/dev/null)" = enabled ]; then
    GREETD_CFG_TOUCHED=0
    rm -f "$GREETD_CFG_BAK"
    for other_dm in gdm3 lightdm sddm; do
        if systemctl cat "${other_dm}.service" >/dev/null 2>&1; then
            systemctl disable "${other_dm}" 2>/dev/null || true
        fi
    done
else
    warn "A greetd beállítása nem ellenőrizhető – ellenőrizd: sudo pi5-touch-home-check"
fi

# ---------------------------------------------------------------------
log "5/7 Hálózat (NetworkManager)"
# A Raspberry Pi OS Lite alapból NetworkManagert használ (nem írjuk felül az /etc/netplan fájlokat).
systemctl enable NetworkManager.service >/dev/null 2>&1 || true
if [ "$(systemctl is-enabled systemd-networkd-wait-online.service 2>/dev/null)" = enabled ]; then
    systemctl disable systemd-networkd-wait-online.service 2>/dev/null &&
        record_change "disable systemd-networkd-wait-online.service"
fi

# ---------------------------------------------------------------------
log "6/7 Bluetooth, SSH"
systemctl enable bluetooth
systemctl enable ssh 2>/dev/null || systemctl enable ssh.socket || true

# ---------------------------------------------------------------------
# Waydroid tároló hozzáadása Debian 13 (trixie) rendszerhez (GPG + deb822, curl | bash nélkül)
setup_waydroid_repo() {
    local keyring="${1:-$WAYDROID_KEYRING}"
    local sources="${2:-$WAYDROID_SOURCES}"
    local gpg_url="${PTH_WAYDROID_GPG_URL:-https://repo.waydro.id/waydroid.gpg}"
    local repo_url="${PTH_WAYDROID_REPO_URL:-https://repo.waydro.id/}"
    install -d -m 755 "$(dirname "$keyring")" "$(dirname "$sources")"

    download_waydroid_key() {
        rm -f "${keyring}.tmp"
        curl -fsSL --connect-timeout 15 --max-time 60 "$gpg_url" -o "${keyring}.tmp" || return 1
        # Ellenőrzés: nem üres és OpenPGP kulcs (nem HTML hibaoldal)
        python3 - "${keyring}.tmp" <<'PY' || return 1
import sys
data = open(sys.argv[1], "rb").read()
if len(data) < 64:
    sys.exit(1)
if not (data.startswith(b"-----BEGIN PGP PUBLIC KEY BLOCK-----") or (data[0] & 0x80) != 0):
    sys.exit(1)
PY
    }

    if ! retry_net "Waydroid GPG kulcs letöltése" download_waydroid_key; then
        rm -f "${keyring}.tmp"
        return 1
    fi
    chmod 644 "${keyring}.tmp"
    mv -f "${keyring}.tmp" "$keyring"

    cat > "${sources}.tmp" <<EOF
Types: deb
URIs: $repo_url
Suites: trixie
Components: main
Signed-By: $keyring
EOF
    chmod 644 "${sources}.tmp"
    mv -f "${sources}.tmp" "$sources"
    return 0
}

log "7/7 Waydroid (Android – opcionális)"
WAYDROID_OK=1
if ! dpkg -s waydroid >/dev/null 2>&1; then
    if ! setup_waydroid_repo; then
        WAYDROID_OK=0
        warn "A Waydroid tároló (trixie) nem állítható be – az Android most kimarad."
        warn "Később újrafuttatható: sudo bash $0"
    elif ! retry_net "Waydroid csomaglista frissítése" apt-get "${APT_LOCK_WAIT[@]}" update ||
         ! retry_net "Waydroid csomag telepítése" apt-get "${APT_LOCK_WAIT[@]}" -y install waydroid; then
        WAYDROID_OK=0
        warn "A waydroid csomag nem telepíthető a trixie tárolóból."
        warn "Az Android kimarad; később: sudo bash $0"
    fi
fi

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

# Waydroid rendszerszintű hálózati és leállítási beállításai (a waydroid csomag
# telepítése után: sysctl ip_forward, iptables-nft PATH drop-in, lxc-unfreeze, lxc-net ki)
configure_waydroid_host() {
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

    for u in lxc-net.service lxc.service lxc-monitord.service lxcfs.service; do
        if [ "$(systemctl is-enabled "$u" 2>/dev/null || true)" = enabled ] ||
           systemctl is-active -q "$u" 2>/dev/null; then
            systemctl disable --now "$u" >/dev/null 2>&1 &&
                record_change "disable $u"
        fi
    done
}

install_android_init_once_service() {
    local target_user="$1"
    local state_dir="${2:-/var/lib/pi5-touch-home}"
    local unit_file="${3:-/etc/systemd/system/pi5-touch-home-android-init.service}"
    install -d -m 755 "$state_dir" "$(dirname "$unit_file")"
    printf '%s\n' "$target_user" > "$state_dir/android-init-pending"
    chmod 644 "$state_dir/android-init-pending"
    cat > "$unit_file" <<'EOF'
[Unit]
Description=Pi5 Touch Home: egyszeri Android (Waydroid) befejezes 4K kernelre valtas utan
ConditionPathExists=/var/lib/pi5-touch-home/android-init-pending
After=network-online.target NetworkManager.service
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/opt/pi5-touch-home/android-init-once.sh
TimeoutStartSec=0

[Install]
WantedBy=multi-user.target
EOF
    chmod 644 "$unit_file"
    if command -v systemctl >/dev/null 2>&1 && [ "$unit_file" = "/etc/systemd/system/pi5-touch-home-android-init.service" ]; then
        systemctl daemon-reload >/dev/null 2>&1 || true
        systemctl enable pi5-touch-home-android-init.service >/dev/null 2>&1 || true
    fi
}

if [ "$WAYDROID_OK" = 1 ]; then
    configure_waydroid_host
fi

PS="$(getconf PAGESIZE)"
if [ "$PS" != "4096" ]; then
    if [ "$WAYDROID_OK" = 1 ] && ! android_images_present; then
        install_android_init_once_service "$U"
        echo "  A futó kernel lapmérete $PS (a kernel=kernel8.img újraindítás után lép életbe)."
        echo "  Újraindítás után az Android képfájljai maguktól letöltődnek (egyszeri háttérszolgáltatás, kézi lépés nélkül)."
    else
        warn "A jelenleg futó kernel lapmérete $PS (a kernel=kernel8.img a következő újraindítás után lép életbe)."
    fi
elif [ "$WAYDROID_OK" = 1 ] && ! android_images_present; then
    if ! retry_net "Waydroid Android képfájlok letöltése (waydroid init -s GAPPS)" waydroid init -s GAPPS; then
        warn "Waydroid init nem sikerült – később offline (sudo bash $SRC/android.sh) vagy újrafuttatással pótolható."
    fi
fi

if android_images_present; then
    if [ ! -f /var/lib/pi5-touch-home/android ]; then
        install -d /var/lib/pi5-touch-home
        date +%F > /var/lib/pi5-touch-home/android
    fi
    rm -f /var/lib/pi5-touch-home/android-init-pending /var/lib/pi5-touch-home/waydroid-tuned
    SUDO_USER="$U" /opt/pi5-touch-home/pi5-touch-home-root android-tune "$U" || true
    runuser -u "$U" -- env HOME="$H" python3 /opt/pi5-touch-home/android.py ensure-desktops "$H" >/dev/null 2>&1 || true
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
trap - ERR
rm -f "$GREETD_CFG_BAK"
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
