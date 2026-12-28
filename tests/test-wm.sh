#!/bin/bash
# test-wm.sh – fej nélküli ablakkezelő-teszt: a generált labwc konfiggal (téma, fejléc,
# gombkötések, windowRules) futó labwc-n két próbaablak (Linux + szimulált Android), a
# fejlécgombok virtuális egérrel, teljes képernyő ki / be, és képek az out-wm/ mappába.
# Nincs a CI-ben: fej nélküli labwc és valódi GTK-ablakok kellenek hozzá, a Pi-n futtatandó.
#
#   bash test-wm.sh [WxH ...]        alap: 1280x720 1920x1080, mindkettő Világos + Sötét
#
# Elszigetelés: saját HOME ($T/wmhome), saját XDG_RUNTIME_DIR ($T/run) és saját D-Bus
# munkamenet (dbus-run-session) – az élő asztalhoz, az élő Launcherhez és az éles
# állapotfájlokhoz nem nyúl. Root nem kell.
set -uo pipefail
[ -n "${PTH_PROBE:-}" ] || exec python3 "$(dirname "$0")/probe.py" -- bash "$0" "$@"
T=$HOME/.cache/pi5-touch-home-test

if [ "${1:-}" = "--inner" ]; then
    MODE=$2; THEME=$3
    HM=$T/wmhome; RUN=$T/run
    rm -rf "$HM" "$RUN"
    mkdir -p "$HM/.config/pi5-touch-home" "$HM/.cache/pi5-touch-home" "$HM/.local/share/applications" "$RUN"
    chmod 700 "$RUN"
    printf '{"mode": "%s"}\n' "$MODE" > "$HM/.config/pi5-touch-home/display.json"
    printf '{"setup_done": true}\n' > "$HM/.config/pi5-touch-home/settings.json"
    cp ~/.config/pi5-touch-home/state.json "$HM/.config/pi5-touch-home/" 2>/dev/null || true
    cp ~/.cache/pi5-touch-home/boots.json "$HM/.cache/pi5-touch-home/" 2>/dev/null || true
    BASE_ENV=(HOME="$HM" XDG_RUNTIME_DIR="$RUN" XDG_DATA_HOME="$HM/.local/share" XDG_CONFIG_HOME="$HM/.config"
              GSETTINGS_BACKEND=memory PTH_TPL="$T/tpl" PTH_APP_DIR="$T/src" PTH_TEST=1
              PTH_DEMO_THEME="$THEME" PTH_WLR_RANDR="$T/wr/usr/bin/wlr-randr" PTH_TEST_MODES=1
              PTH_DISPLAY="$T/src/display.py" PTH_ROOT_HELPER=/bin/false
              PTH_FSWATCH_CMD="tail -n 0 -F $RUN/fsfeed")
    # A labwc konfig (rc.xml, themerc-override, menu.xml) és a téma a valódi útvonalon generálódik
    env "${BASE_ENV[@]}" python3 "$T/src/display.py" prepare || { echo "  HIBA: display.py prepare"; exit 1; }
    CFG=$HM/.config/pi5-touch-home/labwc
    [ -s "$CFG/rc.xml" ] || { echo "  HIBA: nincs generált rc.xml"; exit 1; }
    # shellcheck disable=SC2016  # a változókat az autostart (sh) bontja ki, nem ez a szkript
    echo 'echo $WAYLAND_DISPLAY > "$XDG_RUNTIME_DIR/sock"' > "$CFG/autostart"
    sed -i "s#/opt/pi5-touch-home#$T/src#g" "$CFG/rc.xml" "$HM/.config/pi5-touch-home/waybar/config.jsonc"
    # Ikonok a fejléchez: a próbaablakok .desktop fájljai
    ICON_L=/usr/share/icons/hicolor/scalable/apps/org.gnome.TextEditor.svg
    ICON_A=$HM/.local/share/vending.png
    cp ~/.local/share/waydroid/data/icons/com.android.vending.png "$ICON_A" 2>/dev/null || ICON_A=""
    printf '[Desktop Entry]\nType=Application\nName=Jegyzet\nExec=true\nIcon=%s\n' "$ICON_L" \
        > "$HM/.local/share/applications/pth-demo.desktop"
    printf '[Desktop Entry]\nType=Application\nName=Google Play Áruház\nExec=true\nIcon=%s\n' "$ICON_A" \
        > "$HM/.local/share/applications/waydroid.com.android.vending.desktop"

    PIDS=""
    # shellcheck disable=SC2329  # a trap hívja
    cleanup() {
        # shellcheck disable=SC2086  # a PID-lista szándékosan szavakra bomlik
        [ -n "$PIDS" ] && kill $PIDS 2>/dev/null
        sleep 0.3
        [ -n "${LP:-}" ] && kill "$LP" 2>/dev/null
        wait 2>/dev/null
    }
    trap cleanup EXIT
    env -u WAYLAND_DISPLAY -u DISPLAY "${BASE_ENV[@]}" WLR_BACKENDS=headless WLR_RENDERER=pixman \
        WLR_LIBINPUT_NO_DEVICES=1 labwc -C "$CFG" > "$T/wm-labwc.log" 2>&1 &
    LP=$!
    for _ in $(seq 60); do [ -s "$RUN/sock" ] && break; sleep 0.1; done
    [ -s "$RUN/sock" ] || { echo "  HIBA: a labwc nem indult el (lásd $T/wm-labwc.log)"; exit 1; }
    WAYLAND_DISPLAY="$RUN/$(cat "$RUN/sock")"
    export WAYLAND_DISPLAY
    "$T/wr/usr/bin/wlr-randr" --output HEADLESS-1 --custom-mode "$MODE"
    env "${BASE_ENV[@]}" waybar -c "$HM/.config/pi5-touch-home/waybar/config.jsonc" \
        -s "$HM/.config/pi5-touch-home/waybar/style.css" > "$T/wm-waybar.log" 2>&1 &
    PIDS="$PIDS $!"
    # A saját D-Bus munkamenetben a teszt-Launcher felveheti a nevét (Appváltó a waybar gombról)
    env "${BASE_ENV[@]}" PTH_TEST_BUS=1 python3 "$T/src/launcher.py" > "$T/wm-launcher.log" 2>&1 &
    PIDS="$PIDS $!"
    sleep "${WAIT:-8}"
    env "${BASE_ENV[@]}" python3 "$T/wm_demo_win.py" pth-demo "bevásárlás.txt – Jegyzet" linux "$THEME" \
        > "$T/wm-demo-linux.log" 2>&1 &
    PIDS="$PIDS $!"
    sleep 1.5
    # Az Android-ablak a valódi álló méretet kapja (9:16, a dokk és a fejléc fölött):
    # ezen a legkeskenyebb fejlécen is ki kell férnie mind a 6 gombnak
    read -r PW PH < <(env "${BASE_ENV[@]}" python3 -c '
import re, sys
sys.path.insert(0, sys.argv[1])
import design, display
w, h = (int(v) for v in sys.argv[2].split("x"))
txt = open(sys.argv[3] + "/.config/pi5-touch-home/waybar/config.jsonc", encoding="utf-8").read()
dock = int(re.search(r"\"height\"\s*:\s*(\d+)", txt).group(1))
bar = design.wm_metrics(display.ui_scale(w, 1.0))["bar"]
pw, ch, _x = display.portrait_geometry(w, h, dock, bar_h=bar)
print(pw, ch)' "$T/src" "$MODE" "$HM")
    env "${BASE_ENV[@]}" python3 "$T/wm_demo_win.py" waydroid.com.android.vending "Google Play Áruház" android "$THEME" "$PW" "$PH" \
        > "$T/wm-demo-android.log" 2>&1 &
    PIDS="$PIDS $!"
    # Az Android teljes képernyő figyelője a valódi kóddal; a root segéd helyett egy
    # álcsatorna (fsfeed) adja az „fs=1 / fs=0” sorokat, amit a vezérlő ír
    : > "$RUN/fsfeed"
    env "${BASE_ENV[@]}" python3 "$T/src/fullscreen_watch.py" > "$T/wm-fswatch.log" 2>&1 &
    PIDS="$PIDS $!"
    sleep 2
    env "${BASE_ENV[@]}" python3 "$T/wm_drive.py" "$T/src" "$T/out-wm" "${MODE#*x}p-$THEME" "$MODE" "$THEME"
    exit $?
fi

for b in labwc grim wlrctl wtype waybar dbus-run-session; do
    command -v "$b" >/dev/null || { echo "HIBA: hiányzik: $b"; exit 1; }
done
[ -x "$T/wr/usr/bin/wlr-randr" ] || { echo "HIBA: nincs $T/wr/usr/bin/wlr-randr (tests/upload.sh tölti le)"; exit 1; }
mkdir -p "$T/out-wm"
rm -f "$T"/out-wm/*.png
MODES=("$@"); [ "${#MODES[@]}" -gt 0 ] || MODES=(1280x720 1920x1080)
PASS=0; FAIL=0
for MODE in "${MODES[@]}"; do
    for THEME in ${THEMES:-light dark}; do
        echo "== $MODE, $THEME =="
        OUTP=$(dbus-run-session -- bash "$0" --inner "$MODE" "$THEME" 2>>"$T/wm-stderr.log")
        RC=$?
        printf '%s\n' "$OUTP"
        P=$(printf '%s\n' "$OUTP" | grep -c '^  OK:')
        F=$(printf '%s\n' "$OUTP" | grep -c '^  HIBA:')
        [ "$RC" -ne 0 ] && [ "$F" -eq 0 ] && F=1
        PASS=$((PASS + P)); FAIL=$((FAIL + F))
    done
done
echo "Eredmény: $PASS OK, $FAIL HIBA (képek: $T/out-wm/)"
[ "$FAIL" -eq 0 ]
