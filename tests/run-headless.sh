#!/bin/bash
# run-headless.sh WxH kimenet.png [VAR=érték ...] – fej nélküli labwc + waybar + launcher, grim kép
# Kilépési kód: 0 = a kép elkészült és a launcher hiba nélkül futott, 1 = hiba
# (Python Traceback / kivétel a naplóban, a launcher idő előtt leállt, nincs kép,
# vagy PTH_TEST_BOUNDS=1 mellett az oldal nem tölti ki a képernyő szélességét – ez csak a
# kezdőlapra érvényes: a többi oldalnak szándékosan 56 px-es oldalsó margója van).
# Opcionális: PRE='parancs' (a launcher előtt fut), WAIT=mp (alap: 9), SCALE=felületméret (alap: 1.0).
# Nem teszt, hanem eszköz a képernyőképekhez; nincs a CI-ben, mert labwc és kijelző-verem kell hozzá.
set -euo pipefail
[ -n "${PTH_PROBE:-}" ] || exec python3 "$(dirname "$0")/probe.py" -- bash "$0" "$@"
[ "$#" -ge 2 ] || { echo "használat: run-headless.sh WxH kimenet.png [VAR=érték ...]" >&2; exit 64; }
[[ "$1" =~ ^[0-9]+x[0-9]+$ ]] || { echo "hibás felbontás: $1 (pl. 1280x720)" >&2; exit 64; }
T=$HOME/.cache/pi5-touch-home-test; MODE=$1; OUT=$2; shift 2
W=${MODE%x*}
H=$T/home; mkdir -p "$H/.config/pi5-touch-home" "$H/.cache/pi5-touch-home"
# A kért mód a display.json-ba: enélkül a display.py apply az alap 1280x720-at állítaná be
printf '{"mode": "%s", "scale_factor": %s}\n' "$MODE" "${SCALE:-1.0}" > "$H/.config/pi5-touch-home/display.json"
[ -f "$H/.config/pi5-touch-home/state.json" ] || cp ~/.config/pi5-touch-home/state.json "$H/.config/pi5-touch-home/" 2>/dev/null || true
cp ~/.cache/pi5-touch-home/boots.json "$H/.cache/pi5-touch-home/" 2>/dev/null || true
ERRLOG="${PTH_ERROR_LOG:-$H/.cache/pi5-touch-home/errors.log}"
ERR0=$(stat -c %s "$ERRLOG" 2>/dev/null || echo 0)
echo "echo \$WAYLAND_DISPLAY > $T/sock" > "$T/cfg/autostart"; rm -f "$T/sock" "$T/$OUT"
LP=""; WP=""; PP=""
cleanup() {
    # shellcheck disable=SC2086  # a PID-lista szándékosan szavakra bomlik (az üres kimarad)
    [ -n "$PP$WP" ] && { kill $PP $WP 2>/dev/null || true; }
    sleep 0.3
    [ -n "$LP" ] && { kill "$LP" 2>/dev/null || true; }
    wait 2>/dev/null || true
}
trap cleanup EXIT
fail() { echo "run-headless: HIBA – $*" >&2; exit 1; }

env -u WAYLAND_DISPLAY -u DISPLAY WLR_BACKENDS=headless WLR_RENDERER=pixman WLR_LIBINPUT_NO_DEVICES=1 \
    labwc -C "$T/cfg" > "$T/labwc.log" 2>&1 &
LP=$!
for _ in $(seq 60); do [ -s "$T/sock" ] && break; sleep 0.1; done
[ -s "$T/sock" ] || fail "a labwc nem indult el (lásd $T/labwc.log)"
WAYLAND_DISPLAY=$(cat "$T/sock")
export WAYLAND_DISPLAY GSETTINGS_BACKEND=memory
"$T/wr/usr/bin/wlr-randr" --output HEADLESS-1 --custom-mode "$MODE"
export HOME=$H PTH_TPL=$T/tpl PTH_APP_DIR=$T/src PTH_WLR_RANDR=$T/wr/usr/bin/wlr-randr PTH_TEST_MODES=1 \
       PTH_DISPLAY=$T/src/display.py PTH_TEST=1
env "$@" python3 "$T/src/display.py" apply
if [ -n "${PRE:-}" ]; then eval "$PRE"; fi
env "$@" waybar -c "$H/.config/pi5-touch-home/waybar/config.jsonc" -s "$H/.config/pi5-touch-home/waybar/style.css" >"$T/waybar.log" 2>&1 &
WP=$!
env "$@" python3 "$T/src/launcher.py" > "$T/launcher.log" 2>&1 &
PP=$!
sleep "${WAIT:-9}"
ALIVE=1; kill -0 "$PP" 2>/dev/null || ALIVE=0
grim "$T/$OUT" || fail "a grim nem készített képet"
cleanup; trap - EXIT

# --- Ellenőrzés ---
ERRS=0
# Python kivétel: „Traceback” vagy egy sor elején álló „…Error: / …Exception:” (a GLib
# figyelmeztetések sorközi „GDBus.Error” szövege nem számít)
if grep -qE '^(Traceback|[A-Za-z_][A-Za-z0-9_.]*(Error|Exception)(: |$))' "$T/launcher.log"; then
    echo "--- launcher.log:" >&2
    grep -E '^(Traceback|[A-Za-z_][A-Za-z0-9_.]*(Error|Exception)(: |$))|line [0-9]' -A3 "$T/launcher.log" | head -30 >&2 || true
    ERRS=$((ERRS + 1))
fi
ERR1=$(stat -c %s "$ERRLOG" 2>/dev/null || echo 0)
if [ "$ERR1" -gt "$ERR0" ]; then
    echo "--- új bejegyzés az errors.log-ban:" >&2
    tail -c +"$((ERR0 + 1))" "$ERRLOG" | head -30 >&2 || true
    ERRS=$((ERRS + 1))
fi
[ "$ALIVE" = 1 ] || { echo "a launcher a képernyőkép előtt leállt" >&2; ERRS=$((ERRS + 1)); }
[ -s "$T/$OUT" ] || { echo "üres vagy hiányzó kép: $T/$OUT" >&2; ERRS=$((ERRS + 1)); }
# PTH_TEST_BOUNDS=1: a látható oldal a teljes szélességet kitölti (x=0, w=W)
case " $* " in *" PTH_TEST_BOUNDS="[!\ ]*)
    B=$(grep -m1 '^BOUNDS page ' "$T/launcher.log" || true)
    if [ "$B" != "BOUNDS page x=0 w=$W" ]; then
        echo "oldalhatár: várt 'BOUNDS page x=0 w=$W', kapott '${B:-semmi}'" >&2
        ERRS=$((ERRS + 1))
    fi ;;
esac
if [ "$ERRS" -eq 0 ]; then
    echo "run-headless: OK ($MODE → $OUT)"
else
    echo "run-headless: HIBA ($ERRS) – $MODE → $OUT" >&2
    exit 1
fi
