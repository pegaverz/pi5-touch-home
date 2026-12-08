#!/bin/bash
# Gyorsbeállítások központ, layer-shell OVERLAY, takarítási zár és fényerő/toast homokozó teszt.
set -uo pipefail
T="$(cd "$(dirname "$0")" && pwd)"
SRC_ROOT="$T/src"
[ -d "$SRC_ROOT" ] || { SRC_ROOT="$(cd "$T/../src" && pwd)"; }

PASS=0; FAIL=0
ok() { echo "  OK: $*"; PASS=$((PASS + 1)); }
bad() { echo "  HIBA: $*"; FAIL=$((FAIL + 1)); }

echo "== 1. pi5-touch-home-root backlight paraméter-ellenőrzés =="
for bad_cmd in \
    "backlight" \
    "backlight -1" \
    "backlight 101" \
    "backlight abc" \
    "backlight 50 extra"
do
    # shellcheck disable=SC2086
    bash "$SRC_ROOT/pi5-touch-home-root" $bad_cmd >/dev/null 2>&1; rc=$?
    if [ "$rc" -eq 64 ]; then
        ok "elutasítva (64): $bad_cmd"
    else
        bad "hibás rc=$rc (várt: 64): $bad_cmd"
    fi
done

echo "== 2. gtk4-layer-shell: Takarítási zár (clean_lock.py) + Gyorsbeállítások nem toplevel =="
if [ -f "$T/ls/usr/lib/aarch64-linux-gnu/libgtk4-layer-shell.so.0" ] && command -v labwc >/dev/null 2>&1; then
    export GI_TYPELIB_PATH="$T/ls/usr/lib/aarch64-linux-gnu/girepository-1.0${GI_TYPELIB_PATH:+:$GI_TYPELIB_PATH}"
    export LD_LIBRARY_PATH="$T/ls/usr/lib/aarch64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

    OUT_D="$T/out-qs-test"
    mkdir -p "$OUT_D" "$T/home/.config/pi5-touch-home" "$T/home/.cache/pi5-touch-home"
    echo "echo \$WAYLAND_DISPLAY > $T/sock-qs" > "$T/cfg/autostart"
    rm -f "$T/sock-qs"
    env -u WAYLAND_DISPLAY -u DISPLAY WLR_BACKENDS=headless WLR_RENDERER=pixman WLR_LIBINPUT_NO_DEVICES=1 \
        labwc -C "$T/cfg" > "$T/qs-labwc.log" 2>&1 &
    LP=$!
    for _ in $(seq 60); do [ -s "$T/sock-qs" ] && break; sleep 0.1; done
    if [ -s "$T/sock-qs" ]; then
        W=$(cat "$T/sock-qs")
        export WAYLAND_DISPLAY="$W"
        "$T/wr/usr/bin/wlr-randr" --output HEADLESS-1 --custom-mode 1280x720 >/dev/null 2>&1 || true

        # Takarítási zár 2 mp-re: ne látszódjon toplevelként, és 2 mp múlva magától lépjen ki
        t0=$(date +%s)
        python3 "$SRC_ROOT/clean_lock.py" --seconds 2 --theme dark --accent sage --ui-scale 0.6667 \
            > "$T/qs-clean.log" 2>&1 &
        CP=$!
        sleep 0.7
        TOPS="$(wlrctl toplevel list 2>/dev/null || true)"
        if grep -qiE 'tisztítása|clean' <<< "$TOPS"; then
            bad "clean_lock toplevelként jelent meg: $TOPS"
        else
            ok "clean_lock layer-shell felületként fut (nem toplevel ablak)"
        fi
        grim "$OUT_D/clean-lock-dark.png" >/dev/null 2>&1 && [ -s "$OUT_D/clean-lock-dark.png" ] \
            && ok "clean_lock képernyőkép elkészült" || bad "clean_lock képernyőkép sikertelen"
        wait "$CP"; rc_c=$?
        dt=$(( $(date +%s) - t0 ))
        [ "$rc_c" -eq 0 ] && [ "$dt" -ge 1 ] && [ "$dt" -le 6 ] \
            && ok "clean_lock 2 mp után magától feloldott (${dt} mp)" || bad "clean_lock kilépés rc=$rc_c dt=${dt}s"

        # Gyorsbeállítások (layer-shell OVERLAY): nem szerepel a toplevel ablakok között
        PTH_TEST=1 PTH_DEMO_QS=1 PTH_DEMO_QS_MEDIA=1 python3 "$SRC_ROOT/launcher.py" \
            > "$T/qs-launcher.log" 2>&1 &
        QSP=$!
        sleep 2.2
        TOPS_QS="$(wlrctl toplevel list 2>/dev/null || true)"
        if grep -qi 'Gyorsbeállítások' <<< "$TOPS_QS"; then
            bad "Gyorsbeállítások toplevelként jelent meg: $TOPS_QS"
        else
            ok "Gyorsbeállítások layer-shell OVERLAY (nem jelenik meg toplevelként)"
        fi
        kill "$QSP" 2>/dev/null || true
        wait "$QSP" 2>/dev/null || true
    else
        bad "headless labwc nem indult el"
    fi
    kill "$LP" 2>/dev/null || true
    wait "$LP" 2>/dev/null || true
else
    echo "  KIHAGYVA: layer-shell vagy labwc nincs ebben a környezetben"
fi

echo
echo "Eredmény: $PASS OK, $FAIL HIBA"
[ "$FAIL" -eq 0 ]
