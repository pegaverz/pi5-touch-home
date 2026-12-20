#!/bin/bash
# =====================================================================
#  Pi5 Touch Home – launcher őrző (automatikus újraindítás + biztonságos mód)
#
#  Használat:
#    launcher-watchdog.sh --once   egyetlen futás (systemd Restart=on-failure alá)
#    launcher-watchdog.sh --loop   belső hurok (tartalék, ha nincs systemd --user)
# =====================================================================
set -u

APP="$(cd "$(dirname "$0")" && pwd)"
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/pi5-touch-home"
CRASH_FILE="${PTH_CRASH_FILE:-$CACHE/launcher-crashes}"
ERR_LOG="${PTH_ERROR_LOG:-$CACHE/errors.log}"
LAUNCHER_PY="${PTH_LAUNCHER_SCRIPT:-$APP/launcher.py}"
SAFE_MODE_PY="${PTH_SAFE_MODE_SCRIPT:-$APP/safe_mode.py}"
PY="${PYTHON:-python3}"
STABLE_SEC="${PTH_WATCHDOG_STABLE_SEC:-5}"
MAX_FAILS="${PTH_WATCHDOG_MAX_FAILS:-3}"

mkdir -p "$CACHE"

session_alive() {
    [ "${PTH_WATCHDOG_NO_WAYLAND:-0}" = 1 ] && return 0
    if [ -n "${LABWC_PID:-}" ] && ! kill -0 "$LABWC_PID" 2>/dev/null; then
        return 1
    fi
    local rt="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    local wd="${WAYLAND_DISPLAY:-wayland-0}"
    [ -S "$rt/$wd" ]
}

read_crashes() {
    local v=""
    [ -f "$CRASH_FILE" ] && v="$(tr -d ' \t\r\n' < "$CRASH_FILE" 2>/dev/null || true)"
    case "$v" in
        ''|*[!0-9]*) echo 0 ;;
        *) echo "$v" ;;
    esac
}

write_crashes() {
    local tmp="$CRASH_FILE.tmp.$$"
    printf '%s\n' "$1" > "$tmp" 2>/dev/null && mv -f "$tmp" "$CRASH_FILE" 2>/dev/null || true
}

log_err() {
    printf -- '--- %s (watchdog pid %s)\n%s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$$" "$1" >> "$ERR_LOG" 2>/dev/null || true
}

mono_sec() {
    local up=""
    if [ -r /proc/uptime ]; then
        read -r up _ < /proc/uptime || up=""
        up="${up%%.*}"
    fi
    case "$up" in
        ''|*[!0-9]*) date +%s ;;
        *) echo "$up" ;;
    esac
}

run_once() {
    session_alive || return 0
    local crashes
    crashes="$(read_crashes)"
    if [ "$crashes" -ge "$MAX_FAILS" ]; then
        log_err "launcher-watchdog: $crashes sikertelen indítás után biztonságos mód indul"
        GTK_A11Y=none "$PY" "$SAFE_MODE_PY"
        local sm_rc=$?
        session_alive || return 0
        # 42 vagy 0-ra nullázott számláló: a gazda vagy a frissítő normál módot kért
        if [ "$sm_rc" -eq 42 ] || [ "$(read_crashes)" -eq 0 ]; then
            write_crashes 0
            return 1
        fi
        return 1
    fi

    local t0 t1 dt rc after err_tmp wayland_lost=0
    err_tmp="$CACHE/.launcher-stderr.$$"
    t0="$(mono_sec)"
    GTK_A11Y=none "$PY" "$LAUNCHER_PY" 2>"$err_tmp"
    rc=$?
    t1="$(mono_sec)"
    if [ -s "$err_tmp" ]; then
        cat "$err_tmp" >&2 || true
        grep -q "Lost connection to Wayland compositor" "$err_tmp" 2>/dev/null && wayland_lost=1
    fi
    rm -f "$err_tmp"
    dt=$((t1 - t0))
    [ "$dt" -lt 0 ] && dt=0

    session_alive || return 0
    # Szabályos leállás (SIGTERM / Ctrl+C / Wayland kapcsolat bontása leállításkor): ne legyen hiba
    if [ "$wayland_lost" -eq 1 ] || [ "$rc" -eq 130 ]; then
        return 0
    fi
    after="$(read_crashes)"
    if [ "$rc" -eq 143 ] && [ "$dt" -ge "$STABLE_SEC" ]; then
        return 1
    fi
    if [ "$rc" -ne 0 ] || [ "$dt" -lt "$STABLE_SEC" ]; then
        local next=$((after + 1))
        write_crashes "$next"
        log_err "launcher leállt (rc=$rc, futási idő=${dt}s, sikertelen sorozat=$next/$MAX_FAILS)"
    fi
    return 1
}

MODE="${1:---once}"
case "$MODE" in
    --once)
        run_once
        exit $?
        ;;
    --loop)
        while session_alive; do
            run_once && break
            session_alive || break
            sleep 1
        done
        exit 0
        ;;
    *)
        echo "Használat: $0 --once | --loop" >&2
        exit 64
        ;;
esac
