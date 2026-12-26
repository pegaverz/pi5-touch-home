#!/bin/bash
# Gyorsbeállítások központ, layer-shell OVERLAY, takarítási zár és fényerő/toast homokozó teszt.
# Nincs a CI-ben: fej nélküli labwc és valódi GTK-ablakok kellenek hozzá, a Pi-n futtatandó.
set -uo pipefail
[ -n "${PTH_PROBE:-}" ] || exec python3 "$(dirname "$0")/probe.py" -- bash "$0" "$@"
T="$(cd "$(dirname "$0")" && pwd)"
SRC_ROOT="$T/src"
[ -d "$SRC_ROOT" ] || { SRC_ROOT="$(cd "$T/../src" && pwd)"; }

export PTH_APP_DIR="$SRC_ROOT"          # a modulok is a próbált forrásból jöjjenek, ne a telepítettből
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
if command -v labwc >/dev/null 2>&1 && command -v wlrctl >/dev/null 2>&1 &&
   python3 -c 'import gi; gi.require_version("Gtk4LayerShell", "1.0")' 2>/dev/null; then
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
        wlr-randr --output HEADLESS-1 --custom-mode 1280x720 >/dev/null 2>&1 || true

        # Takarítási zár 2 mp-re: ne látszódjon toplevelként, és 2 mp múlva magától lépjen ki
        t0=$(date +%s)
        python3 "$SRC_ROOT/clean_lock.py" --seconds 2 --theme dark --ui-scale 0.6667 \
            > "$T/qs-clean.log" 2>&1 &
        CP=$!
        sleep 0.7
        TOPS="$(wlrctl toplevel list 2>/dev/null || true)"
        if grep -qiE 'tisztítása|clean' <<< "$TOPS"; then
            bad "clean_lock toplevelként jelent meg: $TOPS"
        else
            ok "clean_lock layer-shell felületként fut (nem toplevel ablak)"
        fi
        if grim "$OUT_D/clean-lock-dark.png" >/dev/null 2>&1 && [ -s "$OUT_D/clean-lock-dark.png" ]; then
            ok "clean_lock képernyőkép elkészült"
        else
            bad "clean_lock képernyőkép sikertelen"
        fi
        wait "$CP"; rc_c=$?
        dt=$(( $(date +%s) - t0 ))
        if [ "$rc_c" -eq 0 ] && [ "$dt" -ge 1 ] && [ "$dt" -le 6 ]; then
            ok "clean_lock 2 mp után magától feloldott (${dt} mp)"
        else
            bad "clean_lock kilépés rc=$rc_c dt=${dt}s"
        fi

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

        echo "== 3. Hiányzó layer-shell szimuláció: launcher + clean_lock nem omlik össze =="
        HOME="$T/home" GSETTINGS_BACKEND=memory PTH_TEST=1 PTH_NO_LAYER_PRELOAD=1 PTH_TEST_BOUNDS=1 PTH_SIZE=1280x720 \
            python3 - "$SRC_ROOT" > "$T/qs-nols.log" 2>&1 <<'PY' &
import os, sys
sys.path.insert(0, sys.argv[1])
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import GLib
try:
    gi.require_version("Gtk4LayerShell", "1.0")
    from gi.repository import Gtk4LayerShell as LS
    def _boom():
        raise GLib.GError("libgtk4-layer-shell.so.0: simulated missing shared library")
    LS.is_supported = _boom
except Exception:
    pass
import launcher
app = launcher.Launcher()
sys.exit(app.run(None))
PY
        NOLS_P=$!
        ok_nols=0
        for _ in $(seq 60); do
            if grep -q '^BOUNDS page ' "$T/qs-nols.log" 2>/dev/null && kill -0 "$NOLS_P" 2>/dev/null; then
                ok_nols=1
                break
            fi
            kill -0 "$NOLS_P" 2>/dev/null || break
            sleep 0.25
        done
        if [ "$ok_nols" -eq 1 ] && ! grep -q '^Traceback' "$T/qs-nols.log" 2>/dev/null; then
            ok "launcher elindul hiányzó/hibás layer-shell csomag mellett is"
        else
            bad "launcher nem nyílt meg hiányzó layer-shell mellett ($(tail -n 5 "$T/qs-nols.log" 2>/dev/null))"
        fi
        kill "$NOLS_P" 2>/dev/null || true
        wait "$NOLS_P" 2>/dev/null || true

        echo "== 4. launcher-watchdog: 3 hiba után biztonságos mód (safe_mode.py) =="
        WD_D="$T/wd-test"
        rm -rf "$WD_D"; mkdir -p "$WD_D"
        cat > "$WD_D/fail_launcher.py" <<'PY'
import sys
sys.exit(1)
PY
        cat > "$WD_D/fake_safe.py" <<'PY'
import os, sys
open(os.environ["PTH_WD_MARK"], "w").write("safe_started\n")
sys.exit(42)
PY
        WD_ENV=(
            PTH_WATCHDOG_NO_WAYLAND=1
            PTH_CRASH_FILE="$WD_D/crashes"
            PTH_ERROR_LOG="$WD_D/errors.log"
            PTH_LAUNCHER_SCRIPT="$WD_D/fail_launcher.py"
            PTH_SAFE_MODE_SCRIPT="$WD_D/fake_safe.py"
            PTH_WD_MARK="$WD_D/safe_mark"
        )
        for _ in 1 2 3; do
            env "${WD_ENV[@]}" bash "$SRC_ROOT/launcher-watchdog.sh" --once >/dev/null 2>&1 || true
        done
        if [ "$(tr -d '\r\n' < "$WD_D/crashes" 2>/dev/null)" = "3" ]; then
            ok "watchdog 3 összeomlás után rögzítette a számlálót (3)"
        else
            bad "watchdog számláló hibás: $(cat "$WD_D/crashes" 2>/dev/null)"
        fi
        env "${WD_ENV[@]}" bash "$SRC_ROOT/launcher-watchdog.sh" --once >/dev/null 2>&1 || true
        if [ -f "$WD_D/safe_mark" ] && [ "$(tr -d '\r\n' < "$WD_D/crashes" 2>/dev/null)" = "0" ]; then
            ok "3 hiba után biztonságos mód indult, majd újrapróbáláskor nullázott"
        else
            bad "watchdog nem indított biztonságos módot"
        fi

        # Valódi safe_mode.py elindul-e headless labwc-n
        HOME="$T/home" GSETTINGS_BACKEND=memory PTH_TEST=1 PTH_SIZE=1280x720 \
            python3 "$SRC_ROOT/safe_mode.py" > "$T/qs-safe.log" 2>&1 &
        SMP=$!
        ok_sm=0
        for _ in $(seq 60); do
            if grep -qi 'Biztonságos mód' < <(wlrctl toplevel list 2>/dev/null); then
                ok_sm=1
                break
            fi
            kill -0 "$SMP" 2>/dev/null || break
            sleep 0.25
        done
        if [ "$ok_sm" -eq 1 ]; then
            ok "safe_mode.py ablak elindult (Beállítások › Rendszer › Frissítés)"
        else
            bad "safe_mode.py nem nyílt meg ($(tail -n 5 "$T/qs-safe.log" 2>/dev/null))"
        fi
        kill "$SMP" 2>/dev/null || true
        wait "$SMP" 2>/dev/null || true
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
