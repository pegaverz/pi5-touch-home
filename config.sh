#!/bin/bash
# =====================================================================
#  Pi5 Touch Home – felület beállítása (gyors, bármikor újrafuttatható)
#
#  Futtatás (a Pi-n, SSH-n):
#     sudo bash ~/pi5-touch-home/config.sh
#  Utána:  sudo reboot
#
#  Mit csinál:
#   - platform-ellenőrzés (Raspberry Pi OS Lite 64-bit / Debian 13 trixie)
#   - hiányzó csomagok telepítése (packages.txt), a kivezetettek levétele (packages-retired.txt)
#   - launcher.py, display.py, speaker.py, pi5-touch-home-root (/opt/pi5-touch-home)
#   - labwc: nagy ablakgombok, ablakszabályok, gyorsbillentyűk a dokkhoz
#   - alsó sáv: saját (bar.py), tartaléknak a waybar
#   - kézmozdulatok (lisgd), magyar képernyő-billentyűzet (squeekboard)
#   - magyar nyelv (felület, Chromium deb, alap alkalmazások)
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
SRC="$(cd "$(dirname "$0")" && pwd)"
APP=/opt/pi5-touch-home
STATE=/var/lib/pi5-touch-home
export DEBIAN_FRONTEND=noninteractive

log() { echo -e "\n\e[1;32m==> $*\e[0m"; }
warn() { echo -e "\e[1;33m!!  $*\e[0m"; }

# Platform-ellenőrzés MINDEN rendszer-módosítás előtt: meglévő Ubuntu gépen a beépített
# frissítő (stabil és dev csatornán is) így azonnal elutasítja és visszagörgeti ezt a változatot.
check_target_os() {
    local os_file="${PTH_OS_RELEASE:-/etc/os-release}"
    local arch="${PTH_ARCH:-$(uname -m)}"
    local model_file="${PTH_MODEL_FILE:-/proc/device-tree/model}"
    local os_id="" os_ver="" os_code="" os_pretty="" pi_model="" k v

    if [ -n "${PTH_MODEL_FILE:-}" ] || [ -r "$model_file" ]; then
        if [ -r "$model_file" ]; then
            pi_model="$(tr -d '\0\r\n' < "$model_file" 2>/dev/null || true)"
        fi
        case "$pi_model" in
            *"Raspberry Pi 5"*) ;;
            *)
                echo "HIBA: A Pi5 Touch Home kizárólag Raspberry Pi 5 számítógépen támogatott (észlelt: ${pi_model:-ismeretlen})." >&2
                return 1 ;;
        esac
    fi

    case "$arch" in
        aarch64|arm64) ;;
        *)
            echo "HIBA: A Pi5 Touch Home 64 bites (arm64 / aarch64) Raspberry Pi OS Lite rendszert igényel (észlelt: ${arch:-ismeretlen})." >&2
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
        echo "HIBA: A Pi5 Touch Home nem támogatja az Ubuntu rendszert (észlelt: ${os_pretty:-Ubuntu})." >&2
        echo "Szükséges rendszer: Raspberry Pi OS Lite 64-bit (Debian 13 trixie)." >&2
        return 1
    fi

    if [ "$os_id" != "debian" ] || { [ "$os_ver" != "13" ] && [ "$os_code" != "trixie" ]; }; then
        echo "HIBA: A Pi5 Touch Home kizárólag Raspberry Pi OS Lite 64-bit (Debian 13 trixie) rendszeren támogatott (észlelt: ${os_pretty:-ismeretlen})." >&2
        return 1
    fi
    return 0
}
check_target_os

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
    echo "!! HIBA: $desc $max próbálkozás után sem sikerült – a frissítés megállt, a rendszer változatlan maradt." >&2
    return "$rc"
}

# A felhasználó mappájába a felhasználó jogán írunk (runuser): rootként egy felhasználói
# symlink tetszőleges rendszerfájlra mutathatna. A forrás (pl. a frissítő 0700-as root
# tárolója) a felhasználónak nem olvasható, ezért a tartalmat a root adja át stdin-en.
as_user() { runuser -u "$U" -- "$@"; }
user_mkdir() { as_user mkdir -p -- "$@"; }
# user_put CÉL MÓD < tartalom: ideiglenes fájlba, majd atomi mv, a felhasználó jogán
user_put() {
    # shellcheck disable=SC2016  # szándékosan szó szerinti: a belső shell bontja ki
    as_user sh -c 'umask 077; t="$(mktemp "$1.XXXXXX")" || exit 1
        if cat > "$t" && chmod "$2" "$t" && mv -f "$t" "$1"; then exit 0; fi
        rm -f "$t"; exit 1' sh "$1" "$2" || { echo "!! írási hiba: $1" >&2; exit 1; }
}

# Korábbi telepítés? (a „mit kapcsolt ki a telepítő” lista ehhez igazodik)
PREV_INSTALL=0
[ -e "$APP/launcher.py" ] && PREV_INSTALL=1

# put_file CÉL MÓD < tartalom: ideiglenes .new fájlba, majd atomi mv (futó szkriptet
# soha nem írunk felül helyben – a bash menet közben olvassa)
put_file() {
    local dst="$1" mode="$2"
    cat > "$dst.new" || { rm -f "$dst.new"; echo "!! írási hiba: $dst" >&2; exit 1; }
    chmod "$mode" "$dst.new"
    mv -f "$dst.new" "$dst"
}

# Amit a telepítő ténylegesen kikapcsolt / átírt, azt feljegyzi; az uninstall csak ezeket
# állítja vissza. Sorok: "disable UNIT" | "mask UNIT" | "dconf-profile created|backup"
CHANGES_LIST="$STATE/disabled-units"
record_change() {
    install -d -m 755 "$STATE"
    if [ ! -f "$CHANGES_LIST" ]; then
        echo "# Pi5 Touch Home: a telepítő által kikapcsolt / átírt elemek (az uninstall ezeket állítja vissza)" > "$CHANGES_LIST"
    fi
    grep -qxF -- "$1" "$CHANGES_LIST" || echo "$1" >> "$CHANGES_LIST"
}
if [ ! -f "$CHANGES_LIST" ]; then
    install -d -m 755 "$STATE"
    if [ "$PREV_INSTALL" = 1 ]; then
        # Régi telepítés: a korábban kikapcsolt unitok listája nem ismert → az uninstall a
        # régi (beégetett) visszaállítást is lefuttatja, figyelmeztetéssel.
        printf '%s\n' "# legacy – a lista bevezetése előtti telepítés, a korábban kikapcsolt elemek nem ismertek" > "$CHANGES_LIST"
    else
        echo "# Pi5 Touch Home: a telepítő által kikapcsolt / átírt elemek (az uninstall ezeket állítja vissza)" > "$CHANGES_LIST"
    fi
    chmod 644 "$CHANGES_LIST"
fi

# ---------------------------------------------------------------------
log "Hiányzó csomagok (packages.txt)"
[ -f "$SRC/packages.txt" ] || { echo "!! Hiányzik: $SRC/packages.txt" >&2; exit 1; }
REQ_PKGS="$(awk '/#[[:space:]]*optional/{next} {sub(/#.*/, ""); if ($1 != "") print $1}' "$SRC/packages.txt")"
OPT_PKGS="$(awk '/#[[:space:]]*optional/{sub(/#.*/, ""); if ($1 != "") print $1}' "$SRC/packages.txt")"
pkg_installed() {
    [ "$(dpkg-query -W -f='${Status}\n' "$1" 2>/dev/null || true)" = "install ok installed" ]
}
# Amit mi tettünk fel, feljegyezzük: a kivezetett csomagot csak ekkor veszi le a frissítő
record_installed() {
    local p
    for p in "$@"; do
        pkg_installed "$p" || continue
        grep -qxF -- "$p" "$STATE/installed-packages" 2>/dev/null || echo "$p" >> "$STATE/installed-packages"
    done
}
MISSING=""
for p in $REQ_PKGS; do pkg_installed "$p" || MISSING="$MISSING $p"; done
if [ -n "$MISSING" ]; then
    EXTRA_APT=""
    if ! pkg_installed xdg-desktop-portal-gnome; then
        # A nautilus ajánlja az xdg-desktop-portal-gnome csomagot, ami behúzná a gnome-shell/gdm3-at.
        EXTRA_APT="xdg-desktop-portal-gnome-"
    fi
    # dpkg zár: egy éppen futó apt-daily megvárása (legfeljebb 15 perc), 3× próbálkozás
    if ! retry_net "Csomaglista frissítése (apt)" \
            apt-get -o DPkg::Lock::Timeout=900 update; then
        echo "!! HIBA: a csomaglista frissítése sikertelen – a frissítés megállt, a rendszer változatlan maradt." >&2
        exit 1
    fi
    # shellcheck disable=SC2086  # szándékos szóbontás: a hiányzó csomagok külön argumentumok
    if ! retry_net "Csomagok telepítése ($MISSING)" \
            apt-get -o DPkg::Lock::Timeout=900 -y install $MISSING $EXTRA_APT; then
        echo "!! HIBA: a csomagtelepítés sikertelen ($MISSING ) – a frissítés megállt, hogy ne maradjon félkész rendszer." >&2
        exit 1
    fi
    # shellcheck disable=SC2086  # szándékos szóbontás: csomagnevek
    record_installed $MISSING
    STILL_MISSING=""
    for p in $REQ_PKGS; do pkg_installed "$p" || STILL_MISSING="$STILL_MISSING $p"; done
    if [ -n "$STILL_MISSING" ]; then
        echo "!! HIBA: a csomagtelepítés után is hiányzik:$STILL_MISSING – a frissítés megállt." >&2
        exit 1
    fi
fi
OPT_MISSING=""
for p in $OPT_PKGS; do pkg_installed "$p" || OPT_MISSING="$OPT_MISSING $p"; done
if [ -n "$OPT_MISSING" ]; then
    # Opcionális csomag (pl. gstreamer1.0-gtk4 kamera-videóhoz): internet nélkül a frissítés
    # hiba nélkül folytatódik, a felület frissülő képekkel fut tovább, és a következő frissítés pótolja.
    if [ -z "$MISSING" ]; then
        apt-get -o DPkg::Lock::Timeout=900 update || \
            warn "A csomaglista frissítése most nem sikerült – az opcionális csomagok ($OPT_MISSING) később kerülnek fel."
    fi
    # shellcheck disable=SC2086  # szándékos szóbontás: az opcionális csomagok külön argumentumok
    if ! apt-get -o DPkg::Lock::Timeout=900 -y install --no-install-recommends $OPT_MISSING; then
        warn "Az opcionális csomagok ($OPT_MISSING) telepítése most nem sikerült; a felület nélkülük is működik, a következő frissítés pótolja."
    fi
    # shellcheck disable=SC2086  # szándékos szóbontás: csomagnevek
    record_installed $OPT_MISSING
fi

# Magyar locale (Debian 13 / Raspberry Pi OS): /etc/locale.gen engedélyezés + locale-gen
ensure_hu_locale() {
    local lgen="${1:-/etc/locale.gen}"
    if [ -f "$lgen" ]; then
        python3 - "$lgen" <<'PY'
import os, re, sys
p = sys.argv[1]
txt = open(p, encoding="utf-8", errors="surrogateescape").read()
if re.search(r'(?m)^hu_HU\.UTF-8\s+UTF-8\s*$', txt):
    sys.exit(0)
new, n = re.subn(r'(?m)^#\s*(hu_HU\.UTF-8\s+UTF-8)\s*$', r'\1', txt, count=1)
if n == 0:
    sep = "" if (not txt or txt.endswith("\n")) else "\n"
    new = txt + sep + "hu_HU.UTF-8 UTF-8\n"
tmp = p + ".pth-tmp"
with open(tmp, "w", encoding="utf-8", errors="surrogateescape") as f:
    f.write(new)
    f.flush()
    os.fsync(f.fileno())
os.chmod(tmp, 0o644)
os.replace(tmp, p)
PY
    fi
}
ensure_hu_locale /etc/locale.gen
if ! grep -qiE '^hu_HU\.utf-?8$' < <(locale -a 2>/dev/null); then
    locale-gen >/dev/null || true
fi
update-locale LANG=hu_HU.UTF-8 LANGUAGE=hu:en || true

# lisgd olvassa az érintőképernyőt -> input csoport
# vcgencmd (táp feszültség) -> video csoport
usermod -aG input,video "$U"

# ---------------------------------------------------------------------
log "Launcher és munkamenet ($APP)"
install -d "$APP/labwc" "$APP/waybar" "$APP/yt-ext" "$APP/icons"
install -m 755 "$SRC/src/launcher.py" "$APP/launcher.py"
install -m 644 "$SRC/PLATFORM" "$APP/PLATFORM"
install -m 755 "$SRC/src/android-init-once.sh" "$APP/android-init-once.sh"
install -m 644 -o root -g root "$SRC/src/android_setup.py" "$APP/android_setup.py"
install -m 755 "$SRC/src/safe_mode.py" "$APP/safe_mode.py"
install -m 755 "$SRC/src/launcher-watchdog.sh" "$APP/launcher-watchdog.sh"
install -m 644 "$SRC/src/settings.py" "$APP/settings.py"
install -m 755 "$SRC/src/event_log.py" "$APP/event_log.py"
install -m 644 "$SRC/src/navigation.py" "$APP/navigation.py"
install -m 644 "$SRC/src/chromium_pwa.py" "$APP/chromium_pwa.py"
install -m 644 "$SRC/src/pth_fwcfg.py" "$APP/pth_fwcfg.py"
install -m 644 "$SRC/src/android.py" "$APP/android.py"
install -m 644 "$SRC/src/android_header.py" "$APP/android_header.py"
install -m 644 "$SRC/src/android_splash.py" "$APP/android_splash.py"
install -m 644 "$SRC/src/fs_transition.py" "$APP/fs_transition.py"
install -m 644 "$SRC/src/app_exit.py" "$APP/app_exit.py"
install -m 644 "$SRC/src/ask_layer.py" "$APP/ask_layer.py"
install -m 644 "$SRC/src/window_thumbs.py" "$APP/window_thumbs.py"
install -m 644 "$SRC/src/apps_swipe.py" "$APP/apps_swipe.py"
install -m 644 "$SRC/src/idle_watch.py" "$APP/idle_watch.py"
install -m 644 "$SRC/src/photo_frame.py" "$APP/photo_frame.py"
install -m 644 "$SRC/src/screenshot.py" "$APP/screenshot.py"
install -m 644 "$SRC/src/photo_frame_ui.py" "$APP/photo_frame_ui.py"
install -m 644 "$SRC/src/settings_photo.py" "$APP/settings_photo.py"
install -m 644 "$SRC/src/android_sleep.py" "$APP/android_sleep.py"
install -m 644 "$SRC/src/android_ui.py" "$APP/android_ui.py"
install -m 644 "$SRC/src/app_filter.py" "$APP/app_filter.py"
install -m 644 "$SRC/src/mime_defaults.py" "$APP/mime_defaults.py"
install -m 755 "$SRC/src/nav.py" "$APP/nav.py"
install -m 755 "$SRC/src/waydroid_input.py" "$APP/waydroid_input.py"
install -m 644 "$SRC/src/waydroid_pyclip.py" "$APP/waydroid_pyclip.py"
if [ -d /usr/lib/python3/dist-packages ] &&
   { [ ! -e /usr/lib/python3/dist-packages/pyclip.py ] || [ -L /usr/lib/python3/dist-packages/pyclip.py ]; }; then
    ln -sfn "$APP/waydroid_pyclip.py" /usr/lib/python3/dist-packages/pyclip.py
fi
install -m 644 "$SRC/src/theme.py" "$APP/theme.py"
install -m 644 "$SRC/src/design.py" "$APP/design.py"
install -m 755 "$SRC/src/system_theme.py" "$APP/system_theme.py"
install -m 644 "$SRC/src/ds.py" "$APP/ds.py"
install -m 644 "$SRC/src/wallpaper.py" "$APP/wallpaper.py"
install -m 644 "$SRC/src/backdrop.py" "$APP/backdrop.py"
install -m 644 "$SRC/src/backdrop_sky.py" "$APP/backdrop_sky.py"
install -m 644 "$SRC/src/dock.py" "$APP/dock.py"
install -m 644 "$SRC/src/dock_layout.py" "$APP/dock_layout.py"
install -m 644 "$SRC/src/weather.py" "$APP/weather.py"
install -m 644 "$SRC/src/app_icons.py" "$APP/app_icons.py"
install -m 644 "$SRC/src/apps_page.py" "$APP/apps_page.py"
install -m 644 "$SRC/src/apps_panel.py" "$APP/apps_panel.py"
install -m 644 "$SRC/src/running_apps.py" "$APP/running_apps.py"
install -m 644 "$SRC/src/toplevels.py" "$APP/toplevels.py"
install -m 644 "$SRC/src/bar_touch.py" "$APP/bar_touch.py"
install -m 644 "$SRC/src/bar_layout.py" "$APP/bar_layout.py"
install -m 644 "$SRC/src/nav_mode.py" "$APP/nav_mode.py"
install -m 644 "$SRC/src/bar_link.py" "$APP/bar_link.py"
install -m 644 "$SRC/src/bar_dock.py" "$APP/bar_dock.py"
install -m 644 "$SRC/src/bar_dock_anim.py" "$APP/bar_dock_anim.py"
install -m 644 "$SRC/src/bar_status.py" "$APP/bar_status.py"
install -m 755 "$SRC/src/bar.py" "$APP/bar.py"
install -m 755 "$SRC/src/bar-run.sh" "$APP/bar-run.sh"
install -m 644 "$SRC/src/edge_glow.py" "$APP/edge_glow.py"
install -m 644 "$SRC/src/live_home.py" "$APP/live_home.py"
install -m 644 "$SRC/src/switcher_flight.py" "$APP/switcher_flight.py"
install -m 644 "$SRC/src/codec_heal.py" "$APP/codec_heal.py"
install -m 644 "$SRC/src/android_bars.py" "$APP/android_bars.py"
install -m 644 "$SRC/src/close_question.py" "$APP/close_question.py"
install -m 755 "$SRC/src/fullscreen_watch.py" "$APP/fullscreen_watch.py"
install -m 644 "$SRC/src/fullscreen_edge.py" "$APP/fullscreen_edge.py"
install -m 644 "$SRC/src/small_window.py" "$APP/small_window.py"
install -m 644 "$SRC/src/window_motion.py" "$APP/window_motion.py"
install -m 755 "$SRC/src/window-size.sh" "$APP/window-size.sh"
install -m 755 "$SRC/src/waybar_nav.py" "$APP/waybar_nav.py"
install -m 644 "$SRC/src/app_switcher.py" "$APP/app_switcher.py"
install -m 644 "$SRC/src/audio.py" "$APP/audio.py"
install -m 644 "$SRC/src/display_brightness.py" "$APP/display_brightness.py"
install -m 644 "$SRC/src/mpris.py" "$APP/mpris.py"
install -m 755 "$SRC/src/clean_lock.py" "$APP/clean_lock.py"
install -m 644 "$SRC/src/toast.py" "$APP/toast.py"
install -m 644 "$SRC/src/announce.py" "$APP/announce.py"
install -m 644 "$SRC/src/announce_timing.py" "$APP/announce_timing.py"
install -m 644 "$SRC/src/announce_caption.py" "$APP/announce_caption.py"
install -m 644 "$SRC/src/volume_popover.py" "$APP/volume_popover.py"
install -m 644 "$SRC/src/topbar.py" "$APP/topbar.py"
install -m 644 "$SRC/src/quick_settings.py" "$APP/quick_settings.py"
install -m 644 "$SRC/src/power_menu.py" "$APP/power_menu.py"
install -m 644 "$SRC/src/preload.py" "$APP/preload.py"
install -m 644 "$SRC/src/post_update.py" "$APP/post_update.py"
install -m 644 "$SRC/src/perf.py" "$APP/perf.py"
install -m 644 "$SRC/src/render_gl.py" "$APP/render_gl.py"
install -m 644 "$SRC/src/settings_frame.py" "$APP/settings_frame.py"
install -m 644 "$SRC/src/netops.py" "$APP/netops.py"
install -m 644 "$SRC/src/settings_net.py" "$APP/settings_net.py"
install -m 644 "$SRC/src/net_model.py" "$APP/net_model.py"
install -m 644 "$SRC/src/net_page.py" "$APP/net_page.py"
install -m 644 "$SRC/src/settings_sound.py" "$APP/settings_sound.py"
install -m 644 "$SRC/src/settings_home.py" "$APP/settings_home.py"
install -m 644 "$SRC/src/settings_android.py" "$APP/settings_android.py"
install -m 644 "$SRC/src/settings_services.py" "$APP/settings_services.py"
install -m 644 "$SRC/src/ha_ws.py" "$APP/ha_ws.py"
install -m 644 "$SRC/src/ha_store.py" "$APP/ha_store.py"
install -m 644 "$SRC/src/ha_model.py" "$APP/ha_model.py"
install -m 644 "$SRC/src/ha_client.py" "$APP/ha_client.py"
install -m 644 "$SRC/src/ha_service.py" "$APP/ha_service.py"
install -m 644 "$SRC/src/settings_ha.py" "$APP/settings_ha.py"
install -m 644 "$SRC/src/ha_text.py" "$APP/ha_text.py"
install -m 644 "$SRC/src/home_panel.py" "$APP/home_panel.py"
install -m 644 "$SRC/src/home_detail.py" "$APP/home_detail.py"
install -m 644 "$SRC/src/home_arrange.py" "$APP/home_arrange.py"
install -m 644 "$SRC/src/ha_temps.py" "$APP/ha_temps.py"
install -m 644 "$SRC/src/ha_cameras.py" "$APP/ha_cameras.py"
install -m 644 "$SRC/src/ha_camera_feed.py" "$APP/ha_camera_feed.py"
install -m 644 "$SRC/src/ha_camera_video.py" "$APP/ha_camera_video.py"
install -m 644 "$SRC/src/ha_weather.py" "$APP/ha_weather.py"
install -m 644 "$SRC/src/home_temps.py" "$APP/home_temps.py"
install -m 644 "$SRC/src/home_cameras.py" "$APP/home_cameras.py"
install -m 644 "$SRC/src/home_light.py" "$APP/home_light.py"
install -m 644 "$SRC/src/home_color.py" "$APP/home_color.py"
install -m 644 "$SRC/src/countdown.py" "$APP/countdown.py"
install -m 644 "$SRC/src/timer_wheel.py" "$APP/timer_wheel.py"
install -m 644 "$SRC/src/timer_page.py" "$APP/timer_page.py"
install -m 644 "$SRC/src/click_link.py" "$APP/click_link.py"
install -m 644 "$SRC/src/home_day.py" "$APP/home_day.py"
install -m 644 "$SRC/src/settings_temps.py" "$APP/settings_temps.py"
install -m 644 "$SRC/src/settings_weather.py" "$APP/settings_weather.py"
# a Kezdőlap widgetjei: a lekerültek ne maradjanak ott
rm -f "$APP"/widget_*.py
install -m 644 "$SRC"/src/widget_*.py "$APP/"
install -m 644 "$SRC/src/settings_place.py" "$APP/settings_place.py"
install -m 644 "$SRC/src/settings_system.py" "$APP/settings_system.py"
install -m 644 "$SRC/src/settings_dev.py" "$APP/settings_dev.py"
install -m 644 "$SRC/src/locate.py" "$APP/locate.py"
install -m 644 "$SRC/src/place_search.py" "$APP/place_search.py"
# v0.3: a régi, egy oszlopos Beállítások oldalkódja megszűnt (a két paneles nézet váltotta)
rm -f "$APP/settings_ui.py" "$APP/announce_card.py"
# saját vonalas ikonkészlet (a Beállítások kategóriái), licence: src/icons/LICENSE.md
install -m 644 "$SRC"/src/icons/*.svg "$SRC/src/icons/LICENSE.md" "$APP/icons/"
install -m 644 "$SRC/src/services_ui.py" "$APP/services_ui.py"
install -m 644 "$SRC/src/tiles.py" "$APP/tiles.py"
install -m 644 "$SRC/src/first_run.py" "$APP/first_run.py"
install -m 644 "$SRC/src/updates.py" "$APP/updates.py"
install -m 644 "$SRC/src/app_update.py" "$APP/app_update.py"
install -m 755 "$SRC/src/keyclick.py" "$APP/keyclick.py"
install -m 644 "$SRC/src/keyclick_feedback.py" "$APP/keyclick_feedback.py"
install -m 755 "$SRC/src/osk_proxy.py" "$APP/osk_proxy.py"
install -m 755 "$SRC/src/osk_layout.py" "$APP/osk_layout.py"
install -m 644 "$SRC/src/squeekboard-hu.yaml" "$APP/squeekboard-hu.yaml"
install -m 755 "$SRC/src/vnc_guard.py" "$APP/vnc_guard.py"
install -m 755 "$SRC/src/bt-reconnect.py" "$APP/bt-reconnect.py"
install -m 755 "$SRC/src/display.py" "$APP/display.py"
install -m 644 "$SRC/src/stream_volume.py" "$APP/stream_volume.py"
install -m 755 "$SRC/src/speaker.py" "$APP/speaker.py"
install -m 644 "$SRC/src/yt-ext/manifest.json" "$APP/yt-ext/manifest.json"
install -m 644 "$SRC/src/yt-ext/inject.js" "$APP/yt-ext/inject.js"
install -m 755 "$SRC/scripts/pack-crx.py" "$APP/pack-crx.py"
install -m 755 -o root -g root "$SRC/src/pi5-touch-home-root" "$APP/pi5-touch-home-root"
install -m 644 -o root -g root "$SRC/src/library_mount.py" "$APP/library_mount.py"
install -m 644 "$SRC/packages.txt" "$APP/packages.txt"
install -m 644 "$SRC/packages-retired.txt" "$APP/packages-retired.txt"
install -m 755 "$SRC/src/retire_packages.py" "$APP/retire_packages.py"
printf '%s\n' "$SRC" > "$APP/source-dir"
chmod 644 "$APP/source-dir"

# Beállításfájl (~/.config/pi5-touch-home/settings.json): ha még nincs, általános alapértékekkel
SETTINGS_DIR="$H/.config/pi5-touch-home"
SETTINGS_FILE="$SETTINGS_DIR/settings.json"
user_mkdir "$SETTINGS_DIR"
as_user python3 "$APP/settings.py" ensure "$SETTINGS_FILE" >/dev/null
as_user chmod 644 "$SETTINGS_FILE" 2>/dev/null || chown -h "$U:$U" "$SETTINGS_FILE"

TZ_VAL="$(as_user python3 "$APP/settings.py" get timezone "$SETTINGS_FILE" 2>/dev/null || echo Europe/Budapest)"
[ -n "$TZ_VAL" ] && timedatectl set-timezone -- "$TZ_VAL" 2>/dev/null || true

PSU_MODE="$(as_user python3 "$APP/settings.py" get power_supply "$SETTINGS_FILE" 2>/dev/null || echo official)"
FW_CFG=/boot/firmware/config.txt
USB_OK=1
# Szekciótudatos ellenőrzés (közös logika: pth_fwcfg.py – [all] / [pi5] / fejléc előtti rész)
USB_ST="$(python3 "$APP/pth_fwcfg.py" usb-status "$FW_CFG" 2>/dev/null || echo unknown)"
if [ "$PSU_MODE" = "non_official" ] && [ -f "$FW_CFG" ] && [ "$USB_ST" != effective ]; then
    USB_OK=0
    if [ "$USB_ST" = ineffective ]; then
        warn "Nem gyári táp van beállítva, de az usb_max_current_enable=1 a $FW_CFG-ben NEM ÉRVÉNYES Pi 5-ön (pl. [pi4]/[cm4] szekcióban van)!"
    else
        warn "Nem gyári táp van beállítva, de a $FW_CFG-ből HIÁNYZIK az usb_max_current_enable=1 sor!"
    fi
    warn "Ne indítsd újra, amíg vissza nem kerül az utolsó [all] részbe (sudo /opt/pi5-touch-home/pi5-touch-home-root psu non_official)."
fi

# Könyvtár mappa: ~/Könyvtár (almappák: Képek, benne Képernyőkép és Képkeret; Dokumentumok, Zene, SSH)
LIB_DIR="$H/Könyvtár"
for sub in Képek Képek/Képernyőkép Képek/Képkeret Dokumentumok Zene SSH; do
    user_mkdir "$LIB_DIR/$sub"
done
# A képernyőképek korábbi helye: ~/Könyvtár/Képernyőképek
as_user python3 "$APP/screenshot.py" migrate || warn "A régi képernyőképek áthelyezése nem sikerült teljesen."

# Parancssori eszközök
install -m 755 "$SRC/src/pi5-touch-home-measure" /usr/local/bin/pi5-touch-home-measure
install -m 755 "$SRC/src/pi5-touch-home-check" /usr/local/bin/pi5-touch-home-check
install -m 755 "$SRC/src/pi5-touch-home-events" /usr/local/bin/pi5-touch-home-events
install -m 755 "$SRC/src/pi5-touch-home-uninstall" /usr/local/bin/pi5-touch-home-uninstall

# Verzió a Rendszer oldalra: a verziókezelt VERSION fájl + opcionális .build-version / git HEAD.
install -d "$STATE"
python3 - "$SRC" "$APP/VERSION" "$STATE/app-installed" <<'EOF'
import hashlib, os, re, subprocess, sys
src, out = sys.argv[1], sys.argv[2]
state_installed = sys.argv[3] if len(sys.argv) > 3 else ""
release = ""
try:
    release = open(os.path.join(src, "VERSION"), encoding="utf-8").read().strip().splitlines()[0].strip()
except Exception:
    release = ""
commit, full_commit, datum, files = None, None, None, {}


def git_out(*args):
    # A config.sh rootként fut, a forrás a felhasználóé: safe.directory nélkül a git
    # „dubious ownership” hibával megtagadná (a parancssori -c védett beállítás).
    return subprocess.check_output(
        ["git", "-c", "safe.directory=" + os.path.abspath(src), "-c", "core.fsmonitor=false",
         "-c", "core.hooksPath=/dev/null", "-C", src] + list(args),
        text=True, stderr=subprocess.DEVNULL).strip()


# Git munkakönyvtárnál a valódi HEAD az elsődleges: a .build-version csak git
# hookokkal frissül, elavult értéke végtelen „frissítés elérhető” hurkot okozna.
if os.path.exists(os.path.join(src, ".git")):
    try:
        full_commit = git_out("rev-parse", "HEAD")
        commit = git_out("rev-parse", "--short=7", "HEAD")
        datum = git_out("log", "-1", "--format=%cs")
        for ln in git_out("ls-tree", "-r", "HEAD", "setup.sh", "config.sh", "android.sh",
                          "packages.txt", "packages-retired.txt", "VERSION", "PLATFORM", "src/").splitlines():
            meta, _tab, rel = ln.partition("\t")
            p = meta.split()
            if rel and len(p) == 3 and p[1] == "blob":
                files[rel] = p[2]
    except Exception:
        commit, full_commit, datum, files = None, None, None, {}
for meta_name in (".build-version", "VERSION"):
    if commit:
        break
    p_meta = os.path.join(src, meta_name)
    if not os.path.isfile(p_meta):
        continue
    try:
        with open(p_meta, encoding="utf-8") as f:
            for ln in f:
                p = ln.split()
                if len(p) == 2 and p[0] == "commit":
                    commit = p[1]
                elif len(p) == 2 and p[0] == "date":
                    datum = p[1]
                elif len(p) == 3 and p[0] == "file":
                    files[p[2]] = p[1]
    except OSError:
        pass
    if commit:
        break
changed = []
for rel, want in files.items():
    try:
        with open(os.path.join(src, rel), "rb") as f:
            data = f.read()
    except OSError:
        changed.append(rel)
        continue
    if hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() != want:
        changed.append(rel)
parts = []
if release and not release.startswith("commit "):
    parts.append(release)
if commit:
    parts.append(commit)
if datum:
    parts.append(datum)
if not parts:
    parts = ["ismeretlen", "-"]
if changed:
    parts.append("modified")
line = " ".join(parts)
with open(out + ".tmp", "w", encoding="utf-8") as f:
    f.write(line + "\n")
os.chmod(out + ".tmp", 0o644)
os.replace(out + ".tmp", out)
if state_installed and full_commit and re.fullmatch(r"[0-9a-fA-F]{40}", full_commit) and not changed:
    try:
        with open(state_installed + ".tmp", "w", encoding="utf-8") as f:
            f.write(full_commit.lower() + "\n")
        os.chmod(state_installed + ".tmp", 0o644)
        os.replace(state_installed + ".tmp", state_installed)
    except OSError:
        pass
print("  verzió:", line, ("(eltér: " + ", ".join(changed) + ")") if changed else "")
EOF

# SSD hőmérséklet jelszó nélkül, ha az USB-SATA híd engedi (drivetemp)
echo drivetemp > /etc/modules-load.d/pi5-touch-home.conf
modprobe drivetemp 2>/dev/null || true

# Munkamenet-indító: Pi5 Touch Home panel (labwc)
cat > "$APP/start-session.new" <<'EOF'
#!/bin/bash
export XDG_SESSION_TYPE=wayland
export LANG=hu_HU.UTF-8 LANGUAGE=hu:en
export XKB_DEFAULT_LAYOUT=hu XKB_DEFAULT_MODEL=pc105
export SQUEEKBOARD_KEYBOARDSDIR="$HOME/.local/share/squeekboard/keyboards"
# Chromium lemez-gyorsítótár RAM-ban, felhasználónként privát futásidejű könyvtárban
# (/run/user/UID/pi5-touch-home/chromium-cache, tmpfs, 0700; nem a közös /tmp alatt)
CHROMIUM_CACHE_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/pi5-touch-home/chromium-cache"
mkdir -p "$CHROMIUM_CACHE_DIR" 2>/dev/null || true
APP=/opt/pi5-touch-home
CACHE="$HOME/.cache/pi5-touch-home"
mkdir -p "$CACHE"
# A felhasználónév a folyamat valódi azonosítójából (mint a Python oldalon a getpass.getuser()),
# nem a $USER környezeti változóból: az a greetd / PAM beállításától függően üres vagy más lehet
ME="$(id -un 2>/dev/null || id -u)"
cleanup() {
    local hit=0
    systemctl --user stop pi5-touch-home-launcher.service pi5-touch-home-bar.service >/dev/null 2>&1 || true
    pkill -u "$ME" -f "$APP/bar-run.sh" && hit=1
    pkill -u "$ME" -f "$APP/bar.py" && hit=1
    pkill -u "$ME" -x waybar && hit=1
    pkill -u "$ME" -f "^[^ ]*python3? $APP/osk_proxy[.]py" && hit=1
    pkill -u "$ME" -x squeekboard && hit=1
    pkill -u "$ME" -x lisgd && hit=1
    pkill -u "$ME" -f "$APP/vnc_guard.py" && hit=1
    pkill -u "$ME" -x wayvnc && hit=1
    pkill -u "$ME" -f "$APP/launcher.py" && hit=1
    pkill -u "$ME" -f "$APP/safe_mode.py" && hit=1
    pkill -u "$ME" -f "$APP/launcher-watchdog.sh" && hit=1
    pkill -u "$ME" -f "$APP/keyclick.py" && hit=1
    pkill -u "$ME" -f "$APP/waybar_nav.py" && hit=1
    pkill -u "$ME" -f "$APP/gestures.sh" && hit=1
    pkill -u "$ME" -f "$APP/close-visible.sh" && hit=1
    if command -v waydroid >/dev/null 2>&1 && systemctl is-active -q waydroid-container.service 2>/dev/null; then
        sudo -n "$APP/pi5-touch-home-root" waydroid-unfreeze >/dev/null 2>&1 || true
        timeout -k 2 10 waydroid session stop >/dev/null 2>&1 || true
        hit=1
    fi
    [ "$hit" = 1 ] && sleep 0.5 || true
}
run_panel() {
    export XDG_CURRENT_DESKTOP=labwc:wlroots XDG_SESSION_DESKTOP=labwc
    unset DESKTOP_SESSION GNOME_SHELL_SESSION_MODE
    LCFG="$APP/labwc"
    if python3 "$APP/display.py" prepare && [ -f "$HOME/.config/pi5-touch-home/labwc/rc.xml" ]; then
        LCFG="$HOME/.config/pi5-touch-home/labwc"
        set -a; . "$HOME/.config/pi5-touch-home/display.env"; set +a
    fi
    labwc -C "$LCFG"
}
FIRST=1
while true; do
    echo panel > "$HOME/.pi5-touch-home-mode"
    if [ -f "$CACHE/session.log" ] && [ "$(wc -c < "$CACHE/session.log" 2>/dev/null || echo 0)" -ge 1048576 ]; then
        mv -f "$CACHE/session.log" "$CACHE/session.log.1" 2>/dev/null || true
    fi
    echo "$(date '+%F %T') indul: panel" >> "$CACHE/session.log"
    if [ "$FIRST" = 1 ]; then
        FIRST=0
    else
        cleanup
    fi
    (pgrep -u "$ME" -x chromium >/dev/null || pgrep -u "$ME" -x chrome >/dev/null || python3 "$APP/chromium-prefs.py") >/dev/null 2>&1 &
    run_panel
    unset XDG_CURRENT_DESKTOP XDG_SESSION_DESKTOP GNOME_SHELL_SESSION_MODE
    sleep 1
done
EOF
chmod 755 "$APP/start-session.new"
mv -f "$APP/start-session.new" "$APP/start-session"

# Hálózati hangszóró szolgáltatás (:8124) – alapból kikapcsolva (settings.json vezérli)
cat > /etc/systemd/user/pi5-touch-home-speaker.service <<'EOF'
[Unit]
Description=Pi5 Touch Home halozati hangszoro (:8124)
After=pipewire.service pipewire-pulse.service wireplumber.service

[Service]
ExecStart=/usr/bin/python3 /opt/pi5-touch-home/speaker.py
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
EOF
if [ ! -f "$SETTINGS_DIR/speaker.json" ]; then
    printf '{\n  "port": 8124,\n  "token": "",\n  "duck_mode": "pause",\n  "duck_level": 10,\n  "volume": 80,\n  "allowed_hosts": []\n}\n' \
        | user_put "$SETTINGS_DIR/speaker.json" 600
fi
SPEAKER_ON="$(as_user python3 "$APP/settings.py" get speaker.enabled "$SETTINGS_FILE" 2>/dev/null || echo false)"
USER_WANTS="$H/.config/systemd/user/default.target.wants"
if [ "$SPEAKER_ON" = "true" ]; then
    user_mkdir "$USER_WANTS"
    as_user ln -sfn /etc/systemd/user/pi5-touch-home-speaker.service "$USER_WANTS/pi5-touch-home-speaker.service"
    echo "  hangszóró szolgáltatás: bekapcsolva (settings.json)"
    # Aktív tűzfal mellett a port csak a helyi hálózatról legyen elérhető (a speaker.json portja)
    SPK_PORT="$(as_user python3 -I - "$SETTINGS_DIR/speaker.json" <<'PY' 2>/dev/null || echo 8124
import json, sys
try:
    p = int(json.load(open(sys.argv[1], encoding="utf-8")).get("port", 8124))
except Exception:
    p = 8124
print(max(1024, min(65535, p)))
PY
)"
    "$APP/pi5-touch-home-root" speaker-fw on "$SPK_PORT" "$U" >/dev/null 2>&1 || warn "hangszóró tűzfalszabály hiba"
else
    "$APP/pi5-touch-home-root" speaker-fw off >/dev/null 2>&1 || true
    as_user rm -f -- "$USER_WANTS/pi5-touch-home-speaker.service" 2>/dev/null || true
    rm -f /etc/systemd/user/default.target.wants/pi5-touch-home-speaker.service
    echo "  hangszóró szolgáltatás: kikapcsolva (alapérték)"
fi

# Bluetooth automatikus újracsatlakozás szolgáltatás (a settings.json-ban megjegyzett eszközhöz)
cat > /etc/systemd/user/pi5-touch-home-bt-reconnect.service <<'EOF'
[Unit]
Description=Pi5 Touch Home Bluetooth automatikus ujracsatlakozas
After=pipewire.service pipewire-pulse.service wireplumber.service bluetooth.target

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 /opt/pi5-touch-home/bt-reconnect.py

[Install]
WantedBy=default.target
EOF
user_mkdir "$USER_WANTS"
as_user ln -sfn /etc/systemd/user/pi5-touch-home-bt-reconnect.service "$USER_WANTS/pi5-touch-home-bt-reconnect.service"

# Launcher felügyelet (Restart=on-failure + 3 hiba után biztonságos mód)
cat > /etc/systemd/user/pi5-touch-home-launcher.service <<'EOF'
[Unit]
Description=Pi5 Touch Home kezdokepernyo
PartOf=graphical-session.target
StartLimitIntervalSec=0

[Service]
ExecStart=/opt/pi5-touch-home/launcher-watchdog.sh --once
ExecStopPost=-/usr/bin/sudo -n /opt/pi5-touch-home/pi5-touch-home-root fan auto
Restart=on-failure
RestartSec=1
RestartForceExitStatus=SIGTERM
EOF

# Az alsó sáv: a Kezdőlaptól független folyamat, a saját felügyelőjével (saját sáv, baj esetén waybar)
cat > /etc/systemd/user/pi5-touch-home-bar.service <<'EOF'
[Unit]
Description=Pi5 Touch Home also sav
PartOf=graphical-session.target
StartLimitIntervalSec=0

[Service]
ExecStart=/opt/pi5-touch-home/bar-run.sh
Restart=on-failure
RestartSec=1
EOF

# Chromium Preferences javítása (deb profil: ~/.config/chromium/Default/Preferences)
put_file "$APP/chromium-prefs.py" 755 <<'EOF'
#!/usr/bin/env python3
"""Chromium: rendszer címsor (labwc nagy gombjai) + magyar oldalnyelv."""
import os
import sys

here = os.path.dirname(os.path.abspath(__file__))
if here not in sys.path:
    sys.path.insert(0, here)
import chromium_pwa  # noqa: E402

chromium_pwa.ensure_chromium_prefs()
EOF
if ! pgrep -u "$U" -x chromium >/dev/null 2>&1 && ! pgrep -u "$U" -x chrome >/dev/null 2>&1; then
    as_user python3 "$APP/chromium-prefs.py" >/dev/null 2>&1 || true
fi

# Debian / Raspberry Pi OS deb Chromium indítási kapcsolók (/etc/chromium.d/99-pi5-touch-home):
# a /usr/bin/chromium wrapper törli a környezeti CHROMIUM_FLAGS-ot és a /etc/chromium.d/* fájlokat
# olvassa be. Itt adjuk át a panel-kapcsolókat és a display.py által írt ~/.chromium-browser.init-et.
install -d -m 755 /etc/chromium.d
put_file /etc/chromium.d/99-pi5-touch-home 644 <<'EOF'
# Pi5 Touch Home – Chromium (deb) indítási kapcsolók panel módban
case "${XDG_CURRENT_DESKTOP:-}" in
    *labwc*)
        _pth_cache="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/pi5-touch-home/chromium-cache"
        mkdir -p "$_pth_cache" 2>/dev/null || true
        CHROMIUM_FLAGS="$CHROMIUM_FLAGS --lang=hu --accept-lang=hu-HU,hu --password-store=basic --ozone-platform=wayland --enable-wayland-ime --wayland-text-input-version=3 --touch-events=enabled --ignore-gpu-blocklist --enable-gpu-rasterization --enable-zero-copy --enable-remote-extensions --enable-features=IntensiveWakeUpThrottling,QuickIntensiveWakeUpThrottlingAfterLoading,OverlayScrollbar --disable-features=SessionRestoreInfobar --hide-crash-restore-bubble --disk-cache-dir=$_pth_cache --disk-cache-size=134217728"
        if [ -r "$HOME/.chromium-browser.init" ]; then
            . "$HOME/.chromium-browser.init"
        fi
        unset _pth_cache
        ;;
esac
EOF

# YouTube VP9 (AV1 tiltás) + a kijelző felbontásához kötött (720p / 1080p) bővítmény és munkamenet-visszaállítás tiltása deb Chromium policy-val
if command -v chromium >/dev/null 2>&1 || [ -d /etc/chromium ]; then
    POL_OK=0
    POL_DIR=/etc/chromium/policies/managed
    EXT_OUT="$APP/chromium-ext"
    install -d -m 755 "$POL_DIR" "$EXT_OUT"
    if ! command -v openssl >/dev/null 2>&1; then
        warn "Az openssl nincs telepítve – a YouTube VP9 kiegészítő nem csomagolható"
    elif EXT_ID="$(python3 "$APP/pack-crx.py" "$APP/yt-ext" \
            "$EXT_OUT" \
            "$POL_DIR/pi5-touch-home.json" 2>"$APP/.pack-crx.err")" &&
         [ -n "$EXT_ID" ]; then
        echo "  YouTube VP9 kiegészítő és Chromium policy telepítve (policy: $EXT_ID)"
        POL_OK=1
    else
        warn "A YouTube VP9 kiegészítő csomagolása nem sikerült (pack-crx.py): $(tail -n1 "$APP/.pack-crx.err" 2>/dev/null)"
    fi
    if [ "$POL_OK" = 0 ]; then
        printf '{\n  "RestoreOnStartup": 5\n}\n' > "$POL_DIR/pi5-touch-home.json.new"
        chmod 644 "$POL_DIR/pi5-touch-home.json.new"
        mv -f "$POL_DIR/pi5-touch-home.json.new" "$POL_DIR/pi5-touch-home.json"
    fi
    rm -f "$APP/.pack-crx.err"
fi

# Képernyő-billentyűzet ki/be (dokk gomb)
put_file "$APP/osk-toggle.sh" 755 <<'EOF'
#!/bin/bash
# A lenyomás idejével együtt szól: az osk_proxy ebből tudja, hogy koppintás, hosszú nyomás vagy húzás lett-e belőle
if python3 -c 'import sys; sys.path.insert(0,"/opt/pi5-touch-home"); import bar_touch, osk_proxy; sys.exit(0 if osk_proxy.send_osk_ctl("toggle", at=bar_touch.process_start()) else 1)' 2>/dev/null; then
    exit 0
fi
python3 /opt/pi5-touch-home/event_log.py --emit bar click waybar btn=kb >/dev/null 2>&1 &
B="busctl --user"
if $B get-property sm.puri.OSK0 /sm/puri/OSK0 sm.puri.OSK0 Visible 2>/dev/null | grep -q true; then
    V=false
else
    V=true
fi
$B call sm.puri.OSK0 /sm/puri/OSK0 sm.puri.OSK0 SetVisible b "$V"
EOF

# Régi close-visible.sh eltávolítása (v0.3-tól waybar_nav.py figyeli a Wayland topleveleket)
rm -f "$APP/close-visible.sh"

# A régi osztott nézet eltávolítása (v0.7.1-től a labwc szélre pattintása): a futó osztó, a programja és az állapota
pkill -u "$U" -f "^[^ ]*python3? $APP/splitter[.]py" 2>/dev/null || true
rm -f "$APP/splitter.py" "$APP/window_pairs.py" "$APP/icons/win_half.svg"
OLD_SPLIT_RT="/run/user/$(id -u "$U")/pi5-touch-home"
as_user rm -f -- "$OLD_SPLIT_RT/window-pairs.json" "$OLD_SPLIT_RT/window-pairs.json.lock" "$OLD_SPLIT_RT/split-halves.json" \
    "$OLD_SPLIT_RT/splitter.pid" "$OLD_SPLIT_RT/splitter.req" "$OLD_SPLIT_RT/splitter.placed" \
    "$OLD_SPLIT_RT/splitter.ready" "$OLD_SPLIT_RT/splitter.pair" "$H/.cache/pi5-touch-home/splitter.log" \
    "$H/.cache/pi5-touch-home/splitter.log.1" 2>/dev/null || true

# Kézmozdulatok (lisgd az érintőképernyőn)
put_file "$APP/gestures.sh" 755 <<'EOF'
#!/bin/bash
DEV=""
for d in /dev/input/event*; do
    if udevadm info -q property -n "$d" 2>/dev/null | grep -q '^ID_INPUT_TOUCHSCREEN=1'; then
        DEV="$d"; break
    fi
done
if [ -z "$DEV" ] || [ ! -r "$DEV" ]; then
    echo "gestures: nincs olvasható érintőképernyő (input csoport? újraindítás?)" >&2
    sleep 60; exit 1
fi
W=""; H=""
if command -v wlr-randr >/dev/null 2>&1; then
    read -r W H < <(wlr-randr 2>/dev/null | awk '/current/ {split($1,a,"x"); if (a[1]+0>0 && a[2]+0>0) {print a[1], a[2]; exit}}')
fi
if [ -z "$W" ] || [ -z "$H" ]; then
    read -r W H < <(python3 -c '
import json, os
try:
    m = json.load(open(os.path.expanduser("~/.config/pi5-touch-home/display.json"))).get("mode", "")
    w, h = m.split("x", 1)
    if int(w) > 0 and int(h) > 0:
        print(int(w), int(h))
except Exception:
    pass
' 2>/dev/null || true)
fi
W="${W:-1280}"
H="${H:-720}"
# A lisgd szélsávja mindig 50 egység: 720 egység magas képpel minden felbontáson ugyanakkora (kb. 13 mm)
W=$((W * 720 / H)); H=720
N="python3 /opt/pi5-touch-home/nav.py"
# -t: legkisebb út (kb. 19 mm), -m: legfeljebb ennyi ezredmásodperc (a lassú húzás is számít), -r: ennyi
# fokos eltérés fér bele. Alulról a ferde húzás is a Kezdőlap. Az & miatt a parancs nem tartja fel a figyelőt.
exec lisgd -d "$DEV" -w "$W" -h "$H" -t 70 -m 2000 -r 23 \
    -g "1,LR,L,*,R,$N back --source gesture-left &" \
    -g "1,RL,R,*,R,$N back --source gesture-right &" \
    -g "1,DU,B,*,R,$N edge-bottom &" \
    -g "1,DLUR,B,*,R,$N edge-bottom &" \
    -g "1,DRUL,B,*,R,$N edge-bottom &" \
    -g "1,UD,T,*,R,$N edge-top &"
EOF

# ---------------------------------------------------------------------
log "labwc beállítások"
put_file "$APP/labwc/environment" 644 <<'EOF'
XKB_DEFAULT_LAYOUT=hu
XKB_DEFAULT_MODEL=pc105
EOF

put_file "$APP/labwc/autostart" 644 <<'EOF'
dbus-update-activation-environment --systemd WAYLAND_DISPLAY XDG_CURRENT_DESKTOP XDG_SESSION_TYPE LABWC_PID LANG LANGUAGE CHROMIUM_FLAGS XCURSOR_SIZE XKB_DEFAULT_LAYOUT XKB_DEFAULT_MODEL SQUEEKBOARD_KEYBOARDSDIR >/dev/null 2>&1
python3 /opt/pi5-touch-home/display.py apply >/dev/null 2>&1
sh -c 'systemctl --user reset-failed pi5-touch-home-launcher.service >/dev/null 2>&1 || true; systemctl --user restart pi5-touch-home-launcher.service >/dev/null 2>&1 || exec /opt/pi5-touch-home/launcher-watchdog.sh --loop' >/dev/null 2>&1 &
sh -c 'systemctl --user restart pi5-touch-home-bar.service >/dev/null 2>&1 || exec /opt/pi5-touch-home/bar-run.sh' >/dev/null 2>&1 &
sh -c 'sleep 3; d=2; while kill -0 $LABWC_PID 2>/dev/null; do t0=$(date +%s); python3 /opt/pi5-touch-home/osk_proxy.py; [ $(( $(date +%s) - t0 )) -ge 30 ] && d=2; sleep $d; d=$((d * 2)); [ $d -gt 60 ] && d=60; done' >/dev/null 2>&1 &
sh -c 'sleep 2; d=2; while kill -0 $LABWC_PID 2>/dev/null; do t0=$(date +%s); python3 /opt/pi5-touch-home/vnc_guard.py; rc=$?; [ $rc -eq 75 ] && break; [ $(( $(date +%s) - t0 )) -ge 30 ] && d=2; sleep $d; d=$((d * 2)); [ $d -gt 60 ] && d=60; done' >/dev/null 2>&1 &
sh -c 'sleep 4; d=5; while kill -0 $LABWC_PID 2>/dev/null; do t0=$(date +%s); /opt/pi5-touch-home/gestures.sh; [ $(( $(date +%s) - t0 )) -ge 30 ] && d=5; sleep $d; d=$((d * 2)); [ $d -gt 60 ] && d=60; done' >/dev/null 2>&1 &
sh -c 'sleep 4; d=5; while kill -0 $LABWC_PID 2>/dev/null; do t0=$(date +%s); python3 /opt/pi5-touch-home/keyclick.py; [ $(( $(date +%s) - t0 )) -ge 30 ] && d=5; sleep $d; d=$((d * 2)); [ $d -gt 60 ] && d=60; done' >/dev/null 2>&1 &
sh -c 'sleep 5; d=5; while kill -0 $LABWC_PID 2>/dev/null; do t0=$(date +%s); python3 /opt/pi5-touch-home/fullscreen_watch.py; [ $(( $(date +%s) - t0 )) -ge 30 ] && d=5; sleep $d; d=$((d * 2)); [ $d -gt 60 ] && d=60; done' >/dev/null 2>&1 &
EOF

# Tartalék téma (FullHD-képpontban): a display.py a dizájnrendszerből (design.py) generálja
# a valódit a felbontáshoz és témához, a gombképekkel együtt
# (~/.local/share/themes/pi5-touch-home/labwc/); ez csak akkor él, ha az nem fut le.
put_file "$APP/labwc/themerc-override" 644 <<'EOF'
window.button.width: 72
window.button.height: 66
window.button.spacing: 3
window.titlebar.padding.height: 0
window.titlebar.padding.width: 6
border.width: 1
window.label.text.justify: left
window.active.border.color: #f2f4f5
window.inactive.border.color: #323435
window.active.title.bg.color: #131516
window.inactive.title.bg.color: #131516
window.active.label.text.color: #f2f4f5
window.inactive.label.text.color: #a0a6ac
window.active.button.unpressed.image.color: #f2f4f5
window.inactive.button.unpressed.image.color: #a0a6ac
window.button.hover.bg.color: #00000000
snapping.overlay.edge.bg.enabled: yes
snapping.overlay.edge.bg.color: #f2f4f54d
snapping.overlay.edge.border.enabled: yes
snapping.overlay.edge.border.width: 3
snapping.overlay.edge.border.color: #f2f4f5,#111416
EOF

# Ablakmenü: az ablak ikonjára koppintva (a fejléc bal szélén)
put_file "$APP/labwc/menu.xml" 644 <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<openbox_menu>
  <menu id="pth-window" label="Ablak">
    <item label="Bal oldali félre"><action name="Execute" command="/opt/pi5-touch-home/window-size.sh half left" /></item>
    <item label="Jobb oldali félre"><action name="Execute" command="/opt/pi5-touch-home/window-size.sh half right" /></item>
    <item label="Teljes méret">
      <action name="If">
        <query identifier="waydroid*" />
        <then><action name="None" /></then>
        <else><action name="Execute" command="/opt/pi5-touch-home/window-size.sh max" /></else>
      </action>
    </item>
    <item label="Teljes képernyő">
      <action name="If">
        <query identifier="waydroid*" />
        <then><action name="Execute" command="python3 /opt/pi5-touch-home/fullscreen_watch.py toggle" /></then>
        <else><action name="Execute" command="/opt/pi5-touch-home/window-size.sh full" /></else>
      </action>
    </item>
    <separator />
    <item label="Kicsinyítés"><action name="Execute" command="python3 /opt/pi5-touch-home/nav.py minimize --source menu" /></item>
  </menu>
</openbox_menu>
EOF

# rc.xml: sablon (.tpl) → gyorsbillentyűk beillesztése → XML-ellenőrzés → atomi csere
put_file "$APP/labwc/rc.xml.tpl" 644 <<'EOF'
<?xml version="1.0"?>
<labwc_config>
  <theme>
    <name>pi5-touch-home</name>
    <font place="ActiveWindow"><name>Inter Variable</name><size>17</size><weight>semibold</weight></font>
    <font place="InactiveWindow"><name>Inter Variable</name><size>17</size><weight>semibold</weight></font>
    <font place="MenuItem"><name>Inter Variable</name><size>17</size></font>
    <!-- Fejléc (design.py WM_LAYOUT): bal: app ikon + cím; jobb: teljes képernyő (shade),
         teljes méret, kicsinyítés, üres rés (menu), bezárás -->
    <titlebar>
      <layout>icon:shade,max,iconify,menu,close</layout>
      <showTitle>yes</showTitle>
    </titlebar>
    <maximizedDecoration>titlebar</maximizedDecoration>
    <cornerRadius>15</cornerRadius>
  </theme>

  <resistance>
    <screenEdgeStrength>0</screenEdgeStrength>
    <windowEdgeStrength>10</windowEdgeStrength>
    <unSnapThreshold>20</unSnapThreshold>
    <unMaximizeThreshold>80</unMaximizeThreshold>
  </resistance>

  <resize>
    <popupShow>Never</popupShow>
    <drawContents>no</drawContents>
    <cornerRange>48</cornerRange>
    <minimumArea>36</minimumArea>
  </resize>

  <!-- A fejlécénél szélre húzott ablak: bal és jobb szél = fél, sarok = negyed, felső szél = teljes méret. A `range`
       ilyen írásmódja a labwc 0.9.3-tól él. Az alsó szélt a labwc nem tudja külön kikapcsolni (az alsó felet adja) -->
  <snapping>
    <range inner="36" outer="36" />
    <cornerRange>96</cornerRange>
    <overlay>
      <enabled>yes</enabled>
      <delay inner="150" outer="150" />
    </overlay>
    <topMaximize>yes</topMaximize>
    <notifyClient>always</notifyClient>
  </snapping>

  <!-- A régióba tett ablak mérete nem írja felül a tárolt kisebb méretét (small_window.py). pth-small: a kisebb méret;
       pth-osk: a teljes méretű, a többi a félre vagy alsó negyedbe tett ablak helye a billentyűzet fölött (a magasságukat a
       display.py írja be, a neve mondja meg, hova kerül vissza) -->
  <regions>
    <region name="pth-small" x="17%" y="17%" width="66%" height="66%" />
    <region name="pth-osk" x="0%" y="0%" width="100%" height="50%" />
    <region name="pth-osk-left" x="0%" y="0%" width="50%" height="50%" />
    <region name="pth-osk-right" x="50%" y="0%" width="50%" height="50%" />
    <region name="pth-osk-down-left" x="0%" y="0%" width="50%" height="50%" />
    <region name="pth-osk-down-right" x="50%" y="0%" width="50%" height="50%" />
  </regions>

  <keyboard>
    <default />
    <keybind key="W-h" overrideInhibition="yes">
      <action name="ForEach">
        <query identifier="io.pi5touchhome.Launcher" />
        <else><action name="Iconify" /></else>
      </action>
      <action name="ForEach">
        <query identifier="io.pi5touchhome.Launcher" />
        <then><action name="Focus" /></then>
      </action>
      <action name="Execute" command="python3 /opt/pi5-touch-home/nav.py home --from-wh --source keybind" />
    </keybind>
    <keybind key="W-BackSpace" overrideInhibition="yes">
      <action name="Execute" command="python3 /opt/pi5-touch-home/nav.py back --from-keybind" />
    </keybind>
    <!-- Rejtett parancsok (small_window.py): régióból a saját kisebb méretre, az alap kisebb méret, és középre. Az
         utóbbi kettő a félre tett ablakhoz nem nyúl -->
    <keybind key="W-C-A-u" overrideInhibition="yes">
      <action name="If">
        <query identifier="io.pi5touchhome.*" />
        <query identifier="waydroid*" />
        <query maximized="both" />
        <else><action name="UnSnap" /></else>
      </action>
    </keybind>
    <keybind key="W-C-A-s" overrideInhibition="yes">
      <action name="If">
        <query identifier="io.pi5touchhome.*" />
        <query identifier="waydroid*" />
        <query tiled="any" />
        <else>
          <action name="SnapToRegion" region="pth-small" />
          <action name="ResizeRelative" left="0" right="0" top="0" bottom="0" />
        </else>
      </action>
    </keybind>
    <!-- Az ablakmenü bal / jobb oldali fele, ugyanaz, mint a szélre húzás -->
    <keybind key="W-C-A-l" overrideInhibition="yes">
      <action name="If">
        <query identifier="io.pi5touchhome.*" />
        <query identifier="waydroid*" />
        <else><action name="SnapToEdge" direction="left" /></else>
      </action>
    </keybind>
    <keybind key="W-C-A-r" overrideInhibition="yes">
      <action name="If">
        <query identifier="io.pi5touchhome.*" />
        <query identifier="waydroid*" />
        <else><action name="SnapToEdge" direction="right" /></else>
      </action>
    </keybind>
    <keybind key="W-C-A-c" overrideInhibition="yes">
      <action name="If">
        <query identifier="io.pi5touchhome.*" />
        <query identifier="waydroid*" />
        <query tiled="any" />
        <else><action name="AutoPlace" policy="center" /></else>
      </action>
    </keybind>
    <!-- Az ablakok mozgásához (window_motion.py): a kisebb és a teljes méret váltása (az UnSnap a régióból is kivesz:
         enélkül a billentyűzet fölötti méret jönne vissza), és az aktív ablak helye. A láthatatlan
         réteg a mutató belépéseiből olvassa ki az ablak két sarkát; közben a bal alsó képpontján mindig kilép belőle -->
    <keybind key="W-C-A-t" overrideInhibition="yes">
      <action name="If">
        <query identifier="io.pi5touchhome.*" />
        <query identifier="waydroid*" />
        <else>
          <action name="If">
            <query maximized="both" />
            <then><action name="UnSnap" /></then>
            <else><action name="Maximize" /></else>
          </action>
        </else>
      </action>
    </keybind>
    <keybind key="W-C-A-m" overrideInhibition="yes">
      <action name="If">
        <query identifier="io.pi5touchhome.*" />
        <query identifier="waydroid*" />
        <else><action name="Maximize" /></else>
      </action>
    </keybind>
    <keybind key="W-C-A-f" overrideInhibition="yes">
      <action name="If">
        <query identifier="io.pi5touchhome.*" />
        <query identifier="waydroid*" />
        <else><action name="ToggleFullscreen" /></else>
      </action>
    </keybind>
    <keybind key="W-C-A-p" overrideInhibition="yes">
      <action name="WarpCursor" to="output" x="0" y="-1" />
      <action name="WarpCursor" to="window" x="0" y="0" />
      <action name="WarpCursor" to="output" x="0" y="-1" />
      <action name="WarpCursor" to="window" x="-1" y="-1" />
      <action name="WarpCursor" to="output" x="0" y="-1" />
      <action name="WarpCursor" to="window" x="center" y="center" />
      <action name="HideCursor" />
    </keybind>
<!--APP-KEYBINDS-->
<!--ANDROID-KEYBINDS-->
    <keybind key="W-F4" overrideInhibition="yes">
      <action name="If">
        <query identifier="io.pi5touchhome.Launcher" />
        <else>
          <action name="Execute" command="python3 /opt/pi5-touch-home/nav.py close --source keybind" />
        </else>
      </action>
    </keybind>
  </keyboard>

  <mouse>
    <doubleClickTime>500</doubleClickTime>
    <default />
    <!-- A teljes méretű és a félre tett ablak elhúzva a kisebb méretére vált. A billentyűzet fölött (régióban) az
         ablak a helyén marad. A képernyő felső széléről induló húzást a fullscreen_edge.py csíkja nyeli el -->
    <!-- A fejlécre és a gombjaira tett ujjról az app semmit nem tud: a billentyűzet közvetítője (osk_proxy.py) innen tudja meg,
         hogy az érintés nem a mezőnek szólt (t: fejléc, m: nyitva az ikon menüje). A Focus és a Raise a labwc alapértéke -->
    <context name="TitleBar">
      <mousebind button="Left" action="Press">
        <action name="Focus" />
        <action name="Raise" />
        <action name="Execute" command="sh -c 'echo t 1&lt;&gt;&quot;$XDG_RUNTIME_DIR/pi5-touch-home/osk-titlebar&quot;'" />
      </mousebind>
    </context>
    <context name="Title">
      <mousebind button="Left" action="Drag">
        <action name="If">
          <query identifier="waydroid*" />
          <query tiled_region="pth-osk*" maximized="none" />
          <then><action name="None" /></then>
          <else><action name="Move" /></else>
        </action>
      </mousebind>
      <mousebind button="Left" action="DoubleClick">
        <action name="If">
          <query identifier="waydroid*" />
          <query type="dialog" />
          <query identifier="xdg-desktop-portal*" />
          <query identifier="org.freedesktop.impl.portal*" />
          <query identifier="polkit*" />
          <query identifier="org.gnome.polkit*" />
          <query identifier="gcr-prompter" />
          <query identifier="pinentry*" />
          <query identifier="zenity" />
          <query identifier="kdialog" />
          <query identifier="lxqt-sudo" />
          <query identifier="ssh-askpass*" />
          <then><action name="None" /></then>
          <else><action name="Execute" command="/opt/pi5-touch-home/window-size.sh" /></else>
        </action>
      </mousebind>
    </context>
    <!-- Az app ikonja: kis ablakmenü (párbeszédablakon letiltva) -->
    <context name="Icon">
      <mousebind button="Left" action="Click">
        <action name="If">
          <query type="dialog" />
          <query identifier="xdg-desktop-portal*" />
          <query identifier="org.freedesktop.impl.portal*" />
          <query identifier="polkit*" />
          <query identifier="org.gnome.polkit*" />
          <query identifier="gcr-prompter" />
          <query identifier="pinentry*" />
          <query identifier="zenity" />
          <query identifier="kdialog" />
          <query identifier="lxqt-sudo" />
          <query identifier="ssh-askpass*" />
          <then><action name="None" /></then>
          <else>
            <action name="ShowMenu" menu="pth-window"><atCursor>no</atCursor></action>
            <action name="Execute" command="sh -c 'echo m 1&lt;&gt;&quot;$XDG_RUNTIME_DIR/pi5-touch-home/osk-titlebar&quot;'" />
          </else>
        </action>
      </mousebind>
      <mousebind button="Right" action="Click"><action name="None" /></mousebind>
    </context>
    <!-- ⛶ Teljes képernyő (a „shade” gombhely): sáv és fejléc nélkül (párbeszédablakon letiltva) -->
    <context name="Shade">
      <mousebind button="Left" action="Click">
        <action name="If">
          <query type="dialog" />
          <query identifier="xdg-desktop-portal*" />
          <query identifier="org.freedesktop.impl.portal*" />
          <query identifier="polkit*" />
          <query identifier="org.gnome.polkit*" />
          <query identifier="gcr-prompter" />
          <query identifier="pinentry*" />
          <query identifier="zenity" />
          <query identifier="kdialog" />
          <query identifier="lxqt-sudo" />
          <query identifier="ssh-askpass*" />
          <then><action name="None" /></then>
          <else>
            <action name="If">
              <query identifier="waydroid*" />
              <then><action name="Execute" command="python3 /opt/pi5-touch-home/fullscreen_watch.py toggle" /></then>
              <else><action name="Execute" command="/opt/pi5-touch-home/window-size.sh full" /></else>
            </action>
          </else>
        </action>
      </mousebind>
    </context>
    <!-- Üres rés a Bezárás előtt (a „menu” gombhely): szándékosan nem csinál semmit -->
    <context name="WindowMenu">
      <mousebind button="Left" action="Click"><action name="None" /></mousebind>
      <mousebind button="Right" action="Click"><action name="None" /></mousebind>
    </context>
    <context name="Iconify">
      <mousebind button="Left" action="Click">
        <action name="If">
          <query type="dialog" />
          <query identifier="xdg-desktop-portal*" />
          <query identifier="org.freedesktop.impl.portal*" />
          <query identifier="polkit*" />
          <query identifier="org.gnome.polkit*" />
          <query identifier="gcr-prompter" />
          <query identifier="pinentry*" />
          <query identifier="zenity" />
          <query identifier="kdialog" />
          <query identifier="lxqt-sudo" />
          <query identifier="ssh-askpass*" />
          <then><action name="None" /></then>
          <else><action name="Execute" command="python3 /opt/pi5-touch-home/nav.py minimize --source titlebar" /></else>
        </action>
      </mousebind>
    </context>
    <context name="Maximize">
      <mousebind button="Left" action="Click">
        <action name="If">
          <query identifier="waydroid*" />
          <query type="dialog" />
          <query identifier="xdg-desktop-portal*" />
          <query identifier="org.freedesktop.impl.portal*" />
          <query identifier="polkit*" />
          <query identifier="org.gnome.polkit*" />
          <query identifier="gcr-prompter" />
          <query identifier="pinentry*" />
          <query identifier="zenity" />
          <query identifier="kdialog" />
          <query identifier="lxqt-sudo" />
          <query identifier="ssh-askpass*" />
          <then><action name="None" /></then>
          <else><action name="Execute" command="/opt/pi5-touch-home/window-size.sh" /></else>
        </action>
      </mousebind>
    </context>
    <context name="Close">
      <mousebind button="Left" action="Click">
        <action name="Execute" command="python3 /opt/pi5-touch-home/nav.py close --source titlebar" />
      </mousebind>
    </context>
  </mouse>

  <windowRules>
    <!-- Tablet-szerűen minden normál app teljes méretben nyílik (párbeszédablak nem); az
         Android ablak méretét az android.py kezeli (fekvő / álló), azt ez nem érinti. Előtte megkapja a kisebb méretét:
         a ResizeRelative a helyén hagyja, csak kiveszi a régióból, így a Maximize ezt tárolja el. A labwc a három lépésről
         egyetlen méretet küld az appnak, a kis ablak nem villan fel; a teljes képernyőn nyíló appra egyik sem hat -->
    <windowRule identifier="*" type="normal">
      <action name="If">
        <query identifier="waydroid*" />
        <query identifier="io.pi5touchhome.Launcher" />
        <else>
          <action name="SnapToRegion" region="pth-small" />
          <action name="ResizeRelative" left="0" right="0" top="0" bottom="0" />
          <action name="Maximize" />
        </else>
      </action>
    </windowRule>
    <windowRule identifier="io.pi5touchhome.Launcher" title="Kezdőképernyő" serverDecoration="no"
                skipTaskbar="yes" skipWindowSwitcher="yes" fixedPosition="yes">
      <action name="Maximize" />
      <action name="ToggleAlwaysOnBottom" />
    </windowRule>
    <windowRule identifier="io.pi5touchhome.Launcher" title="Appváltó" serverDecoration="no"
                skipTaskbar="yes" skipWindowSwitcher="yes" fixedPosition="yes">
      <action name="Maximize" />
    </windowRule>
<!--ANDROID-WINDOW-RULES-->
  </windowRules>
</labwc_config>
EOF

KEYBINDS="$(PTH_SETTINGS="$SETTINGS_FILE" python3 "$APP/launcher.py" --keybinds)" ||
    { echo "!! A gyorsbillentyűk generálása nem sikerült (launcher.py --keybinds)" >&2; exit 1; }
python3 - "$APP/labwc/rc.xml.tpl" "$APP/labwc/rc.xml.new" "$KEYBINDS" <<'EOF' ||
import sys
import xml.etree.ElementTree as ET
tpl, out, kb = sys.argv[1], sys.argv[2], sys.argv[3]
with open(tpl, encoding="utf-8") as f:
    s = f.read().replace("<!--APP-KEYBINDS-->", kb.rstrip())
ET.fromstring(s)  # érvénytelen XML esetén kivétel → a régi rc.xml marad
with open(out, "w", encoding="utf-8") as f:
    f.write(s)
EOF
    { rm -f "$APP/labwc/rc.xml.new"; echo "!! Érvénytelen rc.xml – a régi marad" >&2; exit 1; }
chmod 644 "$APP/labwc/rc.xml.new"
mv -f "$APP/labwc/rc.xml.new" "$APP/labwc/rc.xml"

# ---------------------------------------------------------------------
log "Tartalék alsó sáv (waybar)"
put_file "$APP/waybar/config.jsonc" 644 <<'EOF'
{
  "layer": "top",
  "position": "bottom",
  "height": 84,
  "spacing": 0,
  "modules-left": ["custom/back", "custom/home", "custom/switcher"],
  "modules-center": [],
  "modules-right": ["custom/kb", "custom/quick"],

  "custom/back":     { "format": "\u200b", "tooltip": false, "tooltip-format": "Vissza",
                       "on-click": "python3 /opt/pi5-touch-home/nav.py back --source waybar" },
  "custom/home":     { "format": "\u200b", "tooltip": false, "tooltip-format": "Kezdőlap",
                       "on-click": "python3 /opt/pi5-touch-home/nav.py home --source waybar" },
  "custom/switcher": { "exec": "trap '' USR1; exec python3 /opt/pi5-touch-home/waybar_nav.py watch switcher",
                       "return-type": "json", "format": "{}", "restart-interval": 1, "tooltip": false,
                       "on-click": "python3 /opt/pi5-touch-home/waybar_nav.py switcher" },
  "custom/kb":       { "exec": "trap '' USR1; exec python3 /opt/pi5-touch-home/waybar_nav.py watch kb",
                       "return-type": "json", "format": "{}", "restart-interval": 1, "tooltip": false,
                       "on-click": "/opt/pi5-touch-home/osk-toggle.sh" },
  "custom/quick":    { "exec": "trap '' USR1; exec python3 /opt/pi5-touch-home/waybar_nav.py watch quick",
                       "return-type": "json", "format": "{}", "restart-interval": 1, "tooltip": false,
                       "on-click": "python3 /opt/pi5-touch-home/waybar_nav.py quick-settings" }
}
EOF

PYTHONPATH="$APP" python3 - "$APP/waybar/style.css.new" "$APP/icons" <<'EOF'
import sys
import design
with open(sys.argv[1], "w", encoding="utf-8") as f:
    f.write(design.build_waybar_css(1.0, "dark", icon_dir=sys.argv[2]) + "\n")
EOF
chmod 644 "$APP/waybar/style.css.new"
mv -f "$APP/waybar/style.css.new" "$APP/waybar/style.css"

# A rendszer alapértelmezett waybar.service user unitja (-c/-s nélkül, felül indítana
# gyári sávot) ne indulhasson el a Pi5 Touch Home alsó navigációs sávja mellett.
install -d -m 755 /etc/systemd/user
ln -sfn /dev/null /etc/systemd/user/waybar.service
rm -f "$H/.config/systemd/user/graphical-session.target.wants/waybar.service" \
      "$H/.config/systemd/user/default.target.wants/waybar.service"
U_UID_WB="$(id -u "$U")"
if [ -S "/run/user/$U_UID_WB/bus" ]; then
    as_user env DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$U_UID_WB/bus" \
        XDG_RUNTIME_DIR="/run/user/$U_UID_WB" \
        systemctl --user daemon-reload >/dev/null 2>&1 || true
    as_user env DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$U_UID_WB/bus" \
        XDG_RUNTIME_DIR="/run/user/$U_UID_WB" \
        systemctl --user stop waybar.service >/dev/null 2>&1 || true
fi
as_user python3 -c "import sys; sys.path.insert(0, '$APP'); import display; display.stop_foreign_waybars()" >/dev/null 2>&1 || true

# ---------------------------------------------------------------------
log "dconf / squeekboard alapbeállítások"
rm -f /usr/share/applications/pi5-touch-home-return.desktop

mkdir -p /etc/dconf/profile /etc/dconf/db/local.d
DCONF_PROFILE=/etc/dconf/profile/user
DCONF_WANT="$(printf 'user-db:user\nsystem-db:local')"
if [ ! -e "$DCONF_PROFILE" ]; then
    record_change "dconf-profile created"
elif [ "$(cat "$DCONF_PROFILE")" != "$DCONF_WANT" ] && [ ! -e "$DCONF_PROFILE.pi5-touch-home-backup" ]; then
    cp -p "$DCONF_PROFILE" "$DCONF_PROFILE.pi5-touch-home-backup"
    record_change "dconf-profile backup"
fi
printf '%s\n' "$DCONF_WANT" | put_file "$DCONF_PROFILE" 644
cat > /etc/dconf/db/local.d/00-pi5-touch-home <<'EOF'
[org/gnome/desktop/session]
idle-delay=uint32 0

[org/gnome/desktop/screensaver]
lock-enabled=false
idle-activation-enabled=false

[org/gnome/settings-daemon/plugins/power]
sleep-inactive-ac-type='nothing'
idle-dim=false

[org/gnome/desktop/a11y/applications]
screen-keyboard-enabled=true

[org/gnome/desktop/input-sources]
sources=[('xkb', 'hu')]
current=uint32 0

[org/gnome/desktop/interface]
text-scaling-factor=1.25

[sm/puri/Squeekboard]
scale-in-horizontal-screen-orientation=1.11042
scale-in-vertical-screen-orientation=0.74028
EOF
dconf update
chmod 644 /etc/dconf/db/local 2>/dev/null || true

# Ha a felhasználói dconf adatbázisban korábban más input-sources ragadt, visszaállítjuk
# a system-db:local által adott magyar kiosztásra (élő session buson vagy dbus-run-sessionnel).
if [ -f "$H/.config/dconf/user" ]; then
    U_UID="$(id -u "$U")"
    if [ -S "/run/user/$U_UID/bus" ]; then
        as_user env DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$U_UID/bus" \
            dconf reset -f /org/gnome/desktop/input-sources/ >/dev/null 2>&1 || true
    elif command -v dbus-run-session >/dev/null 2>&1; then
        as_user dbus-run-session -- \
            dconf reset -f /org/gnome/desktop/input-sources/ >/dev/null 2>&1 || true
    fi
fi

# xdg-desktop-portal: labwc alatt a gtk portal szolgáltassa a Settings (color-scheme) felületet
# (Chromium és PWA-k sötét/világos módja és prefers-color-scheme követése)
install -d -m 755 /etc/xdg-desktop-portal
put_file /etc/xdg-desktop-portal/labwc-portals.conf 644 <<'EOF'
# Pi5 Touch Home – xdg-desktop-portal backend labwc alatt (color-scheme követés)
[preferred]
default=gtk
org.freedesktop.impl.portal.Settings=gtk
EOF

U_UID="$(id -u "$U")"
if [ -S "/run/user/$U_UID/bus" ]; then
    as_user env DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$U_UID/bus" \
        XDG_RUNTIME_DIR="/run/user/$U_UID" \
        systemctl --user try-restart xdg-desktop-portal.service >/dev/null 2>&1 || true
    as_user env DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$U_UID/bus" \
        PTH_SETTINGS="$SETTINGS_FILE" \
        python3 "$APP/system_theme.py" sync --no-android >/dev/null 2>&1 || true
fi

# Magyar képernyő-billentyűzet (alapértelmezett + url / email / terminal cél-nézetek)
KB="$H/.local/share/squeekboard/keyboards"
user_mkdir "$KB"
user_put "$KB/hu.yaml" 644 < "$SRC/src/squeekboard-hu.yaml"
user_put "$KB/hu_wide.yaml" 644 < "$SRC/src/squeekboard-hu.yaml"
for sub in url email terminal; do
    user_mkdir "$KB/$sub"
    user_put "$KB/$sub/hu.yaml" 644 < "$SRC/src/squeekboard-hu.yaml"
    user_put "$KB/$sub/hu_wide.yaml" 644 < "$SRC/src/squeekboard-hu.yaml"
done

# Jelszó nélküli alapértelmezett kulcstartó (egyszemélyes konyhai gép automatikus belépéssel):
# megelőzi a „Choose password for new keyring” (gcr-prompter) ablak felugrását akkor is, ha
# bármelyik alkalmazás a Secret Service API-t hívja. Meglévő kulcstartót nem ír felül.
KEYRING_DIR="$H/.local/share/keyrings"
user_mkdir "$KEYRING_DIR"
as_user chmod 700 "$KEYRING_DIR" 2>/dev/null || chmod 700 "$KEYRING_DIR"
if [ -z "$(find "$KEYRING_DIR" -maxdepth 1 -name '*.keyring' 2>/dev/null)" ]; then
    printf 'Default_keyring' | user_put "$KEYRING_DIR/default" 600
    user_put "$KEYRING_DIR/Default_keyring.keyring" 600 <<'EOF'
[keyring]
display-name=Default keyring
ctime=0
mtime=0
lock-on-idle=false
lock-after=false
EOF
fi

# Alapértelmezett fájltípus-társítások (mappa → nautilus, kép → loupe, PDF → papers, szöveg, videó → mpv)
as_user python3 "$APP/mime_defaults.py" apply --home "$H" >/dev/null ||
    warn "A fájltípus-társítások beállítása nem sikerült (mime_defaults.py)"

# Dokk ikonok és .desktop fájlok a Chromium --app ablakokhoz: egyetlen közös logika a root
# segédben (tiles-sync: URL-ellenőrzés, ikonletöltés a felhasználó jogán, rc.xml gyorsbillentyűk)
SUDO_USER="$U" "$APP/pi5-touch-home-root" tiles-sync "$U" >/dev/null ||
    warn "A webapp ikonok / .desktop fájlok szinkronizálása nem sikerült (tiles-sync) – a következő mentés újra próbálja"

# WiFi energiatakarékosság kikapcsolása (brcmfmac bontások ellen; a rendszer saját fájlját
# nem írja felül, és élőben sem bontja a kapcsolatot). NetworkManager / wlan0 hiányában átlép.
configure_wifi_powersave() {
    local nm_dir="${1:-/etc/NetworkManager/conf.d}" wlan_sys="${2:-/sys/class/net/wlan0}"
    local nm_conf="$nm_dir/zz-pi5-touch-home-wifi-powersave.conf"
    if command -v NetworkManager >/dev/null 2>&1 || [ -d "$nm_dir" ]; then
        install -d -m 755 "$nm_dir"
        put_file "$nm_conf" 644 <<'EOF'
# Pi5 Touch Home – WiFi energiatakarékosság kikapcsolása (brcmfmac bontások ellen)
# A rendszer saját default-wifi-powersave-on.conf fájlját nem írja felül.
[connection]
wifi.powersave = 2
EOF
    fi
    if command -v iw >/dev/null 2>&1 && [ -d "$wlan_sys" ]; then
        # Élő kikapcsolás kapcsolatbontás nélkül (nincs nmcli restart / WiFi ki-be)
        iw dev "$(basename "$wlan_sys")" set power_save off >/dev/null 2>&1 || true
    fi
}
configure_wifi_powersave

# Megmaradó rendszernapló: a Raspberry Pi OS a 40-rpi-volatile-storage.conf fájllal csak a
# memóriában tartja. Azonos kulcsnál a név szerint utolsó kiegészítő fájl érvényesül (zz-).
configure_journal() {
    local jd_dir="${1:-/etc/systemd/journald.conf.d}" jd_conf old=""
    jd_conf="$jd_dir/zz-pi5-touch-home-persistent.conf"
    if [ -f "$jd_conf" ]; then old="$(cat "$jd_conf")"; fi
    install -d -m 755 "$jd_dir"
    put_file "$jd_conf" 644 <<'EOF'
# Pi5 Touch Home – a rendszernapló újraindítás után is megmarad (legfeljebb 200 MB, 1 hónap)
[Journal]
Storage=persistent
SystemMaxUse=200M
MaxRetentionSec=1month
EOF
    if [ "$old" = "$(cat "$jd_conf")" ]; then return 0; fi
    # Azonnal életbe lép: a mostani indítás eddigi naplója is a lemezre kerül
    systemctl restart systemd-journald.service >/dev/null 2>&1 || true
    journalctl --flush >/dev/null 2>&1 || true
}
configure_journal

# Sudoers: csak a szigorúan ellenőrzött root segéd fut jelszó nélkül (a vcgencmd lekérdezések
# is rajta át, fix alparancsként: pi5-touch-home-root vcgencmd …; nyers vcgencmd nincs)
SUDO_FILE=/etc/sudoers.d/pi5-touch-home
echo "$U ALL=(root) NOPASSWD: $APP/pi5-touch-home-root" > "$SUDO_FILE.tmp"
chmod 440 "$SUDO_FILE.tmp"
if visudo -cf "$SUDO_FILE.tmp" >/dev/null; then
    mv -f "$SUDO_FILE.tmp" "$SUDO_FILE"
else
    rm -f "$SUDO_FILE.tmp"
    echo "!! Hibás sudoers sor (visudo -cf) – a $SUDO_FILE nem frissült, a telepítés leáll" >&2
    exit 1
fi

# Órajel állapot inicializálása a config.txt aktuális arm_freq / v3d_freq értékéből
"$APP/pi5-touch-home-root" clock init || true

# Órajel-próba őre (CPU / GPU)
cat > /etc/systemd/system/pi5-touch-home-clock-guard.service <<'EOF'
[Unit]
Description=Pi5 Touch Home: orajel-proba ellenorzese (CPU / GPU)
RequiresMountsFor=/boot/firmware /var/lib
ConditionPathExists=/var/lib/pi5-touch-home/clock-trial

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/opt/pi5-touch-home/pi5-touch-home-root clock boot
ExecStop=/opt/pi5-touch-home/pi5-touch-home-root clock shutdown

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable pi5-touch-home-clock-guard.service >/dev/null 2>&1

# Leálláskor a monitor elhalványul, bárhonnan indul a leállás (frissítés, biztonsági mód, SSH).
# Az egység a rendszer futása alatt végig aktív; az ExecStop a leállás legelején, a fájlrendszerek
# leválasztása előtt fut. Legfeljebb 3 mp, utána SIGKILL, és a leállás megy tovább.
cat > /etc/systemd/system/pi5-touch-home-display-dim.service <<'EOF'
[Unit]
Description=Pi5 Touch Home: a kijelzo elhalvanyitasa leallaskor
RequiresMountsFor=/opt

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/bin/true
ExecStop=-/opt/pi5-touch-home/pi5-touch-home-root display-dim
TimeoutStopSec=3
KillSignal=SIGKILL

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now pi5-touch-home-display-dim.service >/dev/null 2>&1 ||
    warn "pi5-touch-home-display-dim.service nem engedélyezhető"

# SSH: indításkor (az sshd előtt) a lejárt párosítás lezárása (a transient időzítő
# újraindításkor elvész), és a PermitRootLogin no drop-in megléte.
# Korai egység (DefaultDependencies=no): az ssh.socket a sockets.target → basic.target előtt
# indul, ezért az alapértelmezett After=basic.target körbeérő sorrendet adott (ordering cycle:
# ssh.socket → ssh-sync → basic.target → sockets.target → ssh.socket), és a systemd ilyenkor
# véletlenszerűen kidob egy jobot – gyakran épp az ssh.socket-et (nem indult az SSH).
# Most: sysinit.target (helyi fájlrendszerek, tmpfiles: /run/sshd) után, az ssh.socket,
# ssh.service és sockets.target előtt. A Before= csak sorrend: ha ez elbukik, az SSH akkor is indul.
cat > /etc/systemd/system/pi5-touch-home-ssh-sync.service <<'EOF'
[Unit]
Description=Pi5 Touch Home: SSH parositas lezarasa inditaskor, sshd drop-in
DefaultDependencies=no
After=sysinit.target local-fs.target
Before=ssh.socket ssh.service sockets.target shutdown.target
Conflicts=shutdown.target
RequiresMountsFor=/var/lib /opt

[Service]
Type=oneshot
TimeoutStartSec=90
ExecStart=/opt/pi5-touch-home/pi5-touch-home-root ssh sync

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable pi5-touch-home-ssh-sync.service >/dev/null 2>&1
# A meglévő kulcsos kapcsolatok megmaradnak (reload, nem restart; csak az újakra hat)
"$APP/pi5-touch-home-root" ssh sync >/dev/null 2>&1 || warn "SSH szinkronizálási hiba (sshd drop-in)"

# Félbemaradt app-frissítés (áramszünet / leállítás a config.sh alatt) helyreállítása
# indításkor, a felület indulása előtt: a /opt vissza a frissítés előtti mentésből
cat > /etc/systemd/system/pi5-touch-home-update-recover.service <<'EOF'
[Unit]
Description=Pi5 Touch Home: felbemaradt frissites helyreallitasa inditaskor
ConditionPathExists=/var/lib/pi5-touch-home/app-update-pending
RequiresMountsFor=/var/lib /opt
Before=greetd.service display-manager.service

[Service]
Type=oneshot
ExecStart=/opt/pi5-touch-home/pi5-touch-home-root app-update-recover

[Install]
WantedBy=multi-user.target
EOF
# A greetd a gép egy indításán belül csak egyszer indítja az automatikus belépést (jelző:
# /run/greetd.run). Ha a greetd frissül vagy összeomlik, a systemd újraindítja: a jelző törlése
# nélkül ekkor szöveges bejelentkezés jönne, amihez billentyűzet kellene.
configure_greetd_restart() {
    local dir="${1:-/etc/systemd/system/greetd.service.d}"
    install -d -m 755 "$dir"
    put_file "$dir/10-pi5-touch-home.conf" 644 <<'EOF'
[Service]
ExecStartPre=-/bin/rm -f /run/greetd.run
EOF
}
configure_greetd_restart
systemctl daemon-reload
systemctl enable pi5-touch-home-update-recover.service >/dev/null 2>&1 ||
    warn "pi5-touch-home-update-recover.service nem engedélyezhető"

# Napi egyszeri Linux frissítés-ellenőrzés (csak ellenőriz, magától SOHA nem frissít!)
# 75 = épp fut egy frissítés, az ellenőrzés kimaradt (nem hiba)
cat > /etc/systemd/system/pi5-touch-home-update-check.service <<'EOF'
[Unit]
Description=Pi5 Touch Home: napi frissites-ellenorzes (apt, telepites nelkul)
After=network-online.target

[Service]
Type=oneshot
ExecStart=/opt/pi5-touch-home/pi5-touch-home-root update check
SuccessExitStatus=75
EOF
cat > /etc/systemd/system/pi5-touch-home-update-check.timer <<'EOF'
[Unit]
Description=Pi5 Touch Home: napi egyszeri frissites-ellenorzes

[Timer]
OnCalendar=daily
RandomizedDelaySec=30m
Persistent=true

[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable --now pi5-touch-home-update-check.timer >/dev/null 2>&1 || true

# Display manager védelem: egy másik display manager (pl. a gdm3) frissítése a postinst-jében
# újraírhatja a display-manager.service aliast (2026-12-05: unattended-upgrade, gdm3 → GDM
# indult). Minden csomagművelet után a root segéd dm-guard alparancsa visszaállítja a greetd-t
# (alias, /etc/X11/default-display-manager, debconf) és naplóz (journal: pi5-touch-home-dm,
# /var/lib/pi5-touch-home/display-manager.log). Az unattended-upgrades marad bekapcsolva.
# A hook soha nem buktathatja el az aptot (|| true, időkorlát).
DM_HOOK=/etc/apt/apt.conf.d/99pi5-touch-home-display-manager
cat > "$DM_HOOK.pth-tmp" <<'EOF'
// Pi5 Touch Home: keep greetd as the display manager after every dpkg run
// (a gdm3 upgrade rewrites display-manager.service). Removed by pi5-touch-home-uninstall.
DPkg::Post-Invoke { "if [ -x /opt/pi5-touch-home/pi5-touch-home-root ]; then timeout 120 /opt/pi5-touch-home/pi5-touch-home-root dm-guard apt >/dev/null 2>&1 || true; fi"; };
EOF
chmod 644 "$DM_HOOK.pth-tmp"
mv -f "$DM_HOOK.pth-tmp" "$DM_HOOK"
DM_RES="$("$APP/pi5-touch-home-root" dm-guard config 2>&1)" ||
    warn "A greetd nem állítható vissza display managernek: $DM_RES"
case "$DM_RES" in restored:*) warn "A display manager visszaállítva a greetd-re:${DM_RES#restored:}" ;; esac

# ---------------------------------------------------------------------
log "Gyorsabb indulás (felesleges és ütköző szolgáltatások ki)"
OFF=""
DISABLE_CANDIDATES=(
    open-iscsi.service iscsid.socket iscsid.service ModemManager.service
    lxc-net.service lxc.service lxc-monitord.service lxcfs.service
    cups.service cups-browsed.service
    switcheroo-control.service
    wayvnc.service wayvnc-control.service wayvnc-generate-keys.service
    NetworkManager-wait-online.service
    open-vm-tools.service vgauth.service
    multipathd.service multipathd.socket
    e2scrub_reap.service kdump-tools.service
    smartmontools.service
)
if ! systemctl is-active -q systemd-networkd.service 2>/dev/null &&
   [ -z "$(find /etc/networkd-dispatcher -mindepth 2 -type f 2>/dev/null || true)" ]; then
    DISABLE_CANDIDATES+=(networkd-dispatcher.service)
fi
for u in "${DISABLE_CANDIDATES[@]}"; do
    if [ "$(systemctl is-enabled "$u" 2>/dev/null)" = enabled ] ||
       systemctl is-active -q "$u" 2>/dev/null; then
        systemctl disable --now "$u" >/dev/null 2>&1 && { OFF="$OFF $u"; record_change "disable $u"; }
    fi
done

# SMB és WS-Discovery (wsdd2) alapból kikapcsolva (settings.json: smb.enabled = false)
SMB_ON="$(as_user python3 "$APP/settings.py" get smb.enabled "$SETTINGS_FILE" 2>/dev/null || echo false)"
if [ "$SMB_ON" != "true" ] || [ ! -f /etc/samba/pi5-touch-home-share.conf ]; then
    for u in smbd.service nmbd.service wsdd2.service; do
        if [ "$(systemctl is-enabled "$u" 2>/dev/null)" = enabled ] ||
           systemctl is-active -q "$u" 2>/dev/null; then
            systemctl disable --now "$u" >/dev/null 2>&1 && OFF="$OFF $u"
        fi
    done
    "$APP/pi5-touch-home-root" smb sync >/dev/null 2>&1 || true
else
    "$APP/pi5-touch-home-root" smb sync >/dev/null 2>&1 || warn "SMB / wsdd2 szinkronizálási hiba"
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
# Waydroid nftables wrapper (Raspberry Pi OS 6.18+ kernelben nincs ip_tables/iptables-legacy;
# a waydroid-net.sh viszont név szerint az iptables-legacy binárist keresi a PATH-ban).
install -d -m 755 "$APP/waydroid-bin"
for _ipt in iptables ip6tables; do
    printf '#!/bin/sh\nif [ -x /usr/sbin/%s-nft ]; then\n    exec /usr/sbin/%s-nft "$@"\nfi\nexec /usr/sbin/%s-legacy "$@"\n' \
        "$_ipt" "$_ipt" "$_ipt" | put_file "$APP/waydroid-bin/${_ipt}-legacy" 755
done

if systemctl cat waydroid-container.service >/dev/null 2>&1; then
    pkill -f "$APP/waydroid_input.py daemon" 2>/dev/null || true
    # IP-továbbítás és tiszta konténerleállítás (fagyasztott konténernél is lxc-unfreeze előtte)
    install -d /etc/sysctl.d /etc/systemd/system/waydroid-container.service.d
    put_file /etc/sysctl.d/99-pi5-touch-home-waydroid.conf 644 <<'EOF'
# Pi5 Touch Home: Waydroid NAT hálózat továbbítása
net.ipv4.ip_forward = 1
EOF
    sysctl -p /etc/sysctl.d/99-pi5-touch-home-waydroid.conf >/dev/null 2>&1 || true
    put_file /etc/systemd/system/waydroid-container.service.d/10-pi5-touch-home.conf 644 <<'EOF'
[Service]
Environment="PATH=/opt/pi5-touch-home/waydroid-bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
ExecStop=/bin/sh -c 'lxc-unfreeze -P /var/lib/waydroid/lxc -n waydroid >/dev/null 2>&1 || true'
EOF
    systemctl daemon-reload
    if android_images_present; then
        if [ ! -f "$STATE/android" ]; then
            install -d "$STATE"
            date +%F > "$STATE/android"
        fi
        if SUDO_USER="$U" "$APP/pi5-touch-home-root" android-tune "$U" 2>/dev/null; then
            echo "  Waydroid beállítások szinkronizálva (android-tune)"
        fi
        as_user python3 "$APP/android.py" ensure-desktops "$H" >/dev/null 2>&1 || true
        WAYDROID_LOCK=/run/pi5-touch-home-waydroid.lock
        (
            if command -v flock >/dev/null 2>&1; then
                [ -e "$WAYDROID_LOCK" ] || ( umask 077; : >> "$WAYDROID_LOCK" ) 2>/dev/null
                if { exec 9>>"$WAYDROID_LOCK"; } 2>/dev/null; then
                    if ! flock -w 20 9; then
                        warn "Waydroid zár foglalt (20 mp) – a futó konténer ellenőrzése kimaradt"
                        exit 0
                    fi
                fi
            fi
            WD_LXC_ST="$(timeout -k 1 5 lxc-info -P /var/lib/waydroid/lxc -n waydroid -sH 2>/dev/null 9>&- || true)"
            if [ "$WD_LXC_ST" = "RUNNING" ] || [ "$WD_LXC_ST" = "FROZEN" ]; then
                [ "$WD_LXC_ST" = "FROZEN" ] && timeout -k 3 15 lxc-unfreeze -P /var/lib/waydroid/lxc -n waydroid >/dev/null 2>&1 9>&- || true
                if [ "$(timeout -k 3 15 lxc-attach -P /var/lib/waydroid/lxc -n waydroid --clear-env -- /system/bin/getprop persist.waydroid.multi_windows 2>/dev/null 9>&- | tr -d '\r\n')" = "true" ] ||
                   [ "$(timeout -k 3 15 lxc-attach -P /var/lib/waydroid/lxc -n waydroid --clear-env -- /system/bin/getprop persist.waydroid.no_background_subsurface 2>/dev/null 9>&- | tr -d '\r\n')" != "true" ] ||
                   [ "$(timeout -k 3 15 lxc-attach -P /var/lib/waydroid/lxc -n waydroid --clear-env -- /system/bin/getprop ro.surface_flinger.has_wide_color_display 2>/dev/null 9>&- | tr -d '\r\n')" != "false" ] ||
                   [ "$(timeout -k 3 15 lxc-attach -P /var/lib/waydroid/lxc -n waydroid --clear-env -- /system/bin/getprop init.svc.netd 2>/dev/null 9>&- | tr -d '\r\n')" != "running" ]; then
                    timeout -k 3 30 runuser -u "$U" -- waydroid session stop >/dev/null 2>&1 9>&- || timeout -k 3 30 lxc-stop -P /var/lib/waydroid/lxc -n waydroid >/dev/null 2>&1 9>&- || true
                    echo "  Waydroid munkamenet leállítva az új beállításokhoz / hálózat-helyreállításhoz"
                elif [ "$WD_LXC_ST" = "FROZEN" ]; then
                    timeout -k 3 15 lxc-freeze -P /var/lib/waydroid/lxc -n waydroid >/dev/null 2>&1 9>&- || true
                fi
            fi
        )
        if [ -f /usr/share/dbus-1/system-services/id.waydro.Container.service ]; then
            if [ "$(systemctl is-enabled waydroid-container.service 2>/dev/null)" = enabled ]; then
                systemctl disable waydroid-container.service >/dev/null 2>&1 &&
                    { OFF="$OFF waydroid-container.service(on-demand)"; record_change "disable waydroid-container.service"; }
            fi
            echo "  waydroid-container: első használatkor indul (D-Bus aktiválás, gyorsabb boot)"
        else
            systemctl enable waydroid-container.service >/dev/null 2>&1 || true
            echo "  waydroid-container marad (Android telepítve)"
        fi
    else
        rm -f "$STATE/android"
        if [ "$(systemctl is-enabled waydroid-container.service 2>/dev/null)" = enabled ] ||
           systemctl is-active -q waydroid-container.service 2>/dev/null; then
            systemctl disable --now waydroid-container.service >/dev/null 2>&1 &&
                { OFF="$OFF waydroid-container.service"; record_change "disable waydroid-container.service"; }
        fi
    fi
fi
for u in $OFF; do echo "  kikapcsolva: $u"; done
[ -n "$OFF" ] || echo "  nincs új (a korábban kikapcsoltak kikapcsolva maradnak)"
if [ -d /etc/cloud ] && [ ! -f /etc/cloud/cloud-init.disabled ]; then
    echo "a pi5-touch-home config.sh kapcsolta ki (gyorsabb indulás), $(date +%F)" \
        > /etc/cloud/cloud-init.disabled
    echo "  kikapcsolva: cloud-init (vissza: sudo rm /etc/cloud/cloud-init.disabled)"
fi

# greetd belépés "wayland" típusú logind munkamenet legyen
install -d /etc/greetd
put_file /etc/greetd/pi5-touch-home-pam-env.conf 644 <<'EOF'
XDG_SESSION_TYPE OVERRIDE=wayland
EOF
PAM_LINE='session required pam_env.so readenv=0 user_readenv=0 conffile=/etc/greetd/pi5-touch-home-pam-env.conf'
pam_ensure_greetd_env() {
    local pam_file="$1" bak_file="$2" pam_line="$3" tmp="" anchor=""
    [ -f "$pam_file" ] || return 0
    grep -qF 'pi5-touch-home-pam-env.conf' "$pam_file" && return 0
    if grep -q '^@include common-session$' "$pam_file"; then
        anchor='@include common-session'
    elif grep -q '^@include login$' "$pam_file"; then
        # Debian 13 (trixie): /etc/pam.d/greetd a @include login sorral hívja a common-session/pam_systemd-t
        anchor='@include login'
    else
        warn "$pam_file fájlban nincs '@include common-session' vagy '@include login' sor, a PAM sort nem tettem be."
        return 0
    fi
    if [ -n "$bak_file" ] && [ ! -f "$bak_file" ]; then
        install -d -m 755 "$(dirname "$bak_file")"
        cp -p "$pam_file" "$bak_file"
    fi
    tmp="$(mktemp "$(dirname "$pam_file")/.$(basename "$pam_file").pth-XXXXXX")" || return 1
    if awk -v line="$pam_line" -v anchor="$anchor" '
        !done && $0 == anchor { print line; done = 1 }
        { print }
    ' "$pam_file" > "$tmp" &&
       [ -s "$tmp" ] &&
       grep -qF 'pi5-touch-home-pam-env.conf' "$tmp" &&
       grep -qxF "$anchor" "$tmp" &&
       chmod --reference="$pam_file" "$tmp" &&
       mv -f -- "$tmp" "$pam_file"; then
        return 0
    fi
    rm -f "$tmp"
    warn "$pam_file atomi frissítése sikertelen – az eredeti fájl változatlan maradt."
    return 1
}
pam_ensure_greetd_env /etc/pam.d/greetd "$STATE/pam-greetd.bak" "$PAM_LINE" || true

[ -e "$H/.pi5-touch-home-mode" ] || echo panel | user_put "$H/.pi5-touch-home-mode" 644

user_mkdir "$H/.cache/pi5-touch-home"

# ---------------------------------------------------------------------
# A legvégén, amikor már minden más sikerült: egy visszaállításnak ne kelljen csomagot visszatennie
log "Kivezetett csomagok (packages-retired.txt)"
python3 "$APP/retire_packages.py" run ||
    warn "A kivezetett csomagok átnézése nem sikerült, a következő frissítés újra próbálja."

if [ "$USB_OK" = 1 ]; then
    if [ "${PTH_NO_REBOOT_HINT:-0}" != 1 ]; then
        echo
        echo "================================================================"
        echo " Felület beállítva. Indítsd újra:   sudo reboot"
        echo "================================================================"
    fi
else
    echo
    echo "================================================================"
    warn "Felület beállítva, de NE indítsd újra: hiányzik az usb_max_current_enable=1"
    warn "a $FW_CFG-ből: sudo nano $FW_CFG → az utolsó [all] részbe."
    echo "================================================================"
fi
