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
CAM_VIDEO_ACTIVE_FILE="${PTH_CAM_VIDEO_ACTIVE_FILE:-$CACHE/camera-video-active}"
PLANNED_RESTART_FILE="${PTH_PLANNED_RESTART_FILE:-$CACHE/launcher-planned-restart}"
ERR_LOG="${PTH_ERROR_LOG:-$CACHE/errors.log}"
LAUNCHER_PY="${PTH_LAUNCHER_SCRIPT:-$APP/launcher.py}"
SAFE_MODE_PY="${PTH_SAFE_MODE_SCRIPT:-$APP/safe_mode.py}"
RENDER_PY="${PTH_RENDER_SCRIPT:-$APP/render_gl.py}"
PY="${PYTHON:-python3}"
STABLE_SEC="${PTH_WATCHDOG_STABLE_SEC:-5}"
MAX_FAILS="${PTH_WATCHDOG_MAX_FAILS:-3}"
SESSION_WAIT_TENTHS="${PTH_WATCHDOG_SESSION_WAIT_TENTHS:-30}"
STDERR_TAIL_LINES="${PTH_WATCHDOG_STDERR_TAIL_LINES:-20}"

ACTIVE_READER_PID=""
ACTIVE_FIFO=""
ACTIVE_FLAG=""

mkdir -p "$CACHE"

# shellcheck disable=SC2329  # trap EXIT hívja közvetve
cleanup_active() {
    if [ -n "$ACTIVE_READER_PID" ] && kill -0 "$ACTIVE_READER_PID" 2>/dev/null; then
        kill "$ACTIVE_READER_PID" 2>/dev/null || true
        wait "$ACTIVE_READER_PID" 2>/dev/null || true
    fi
    [ -n "$ACTIVE_FIFO" ] && rm -f "$ACTIVE_FIFO" 2>/dev/null || true
    [ -n "$ACTIVE_FLAG" ] && rm -f "$ACTIVE_FLAG" 2>/dev/null || true
    ACTIVE_READER_PID=""
    ACTIVE_FIFO=""
    ACTIVE_FLAG=""
}
trap cleanup_active EXIT

restore_fan_auto() {
    local h="${PTH_ROOT_HELPER:-}"
    if [ -z "$h" ]; then
        [ -n "${PTH_TEST:-}" ] && return 0
        [ -n "${PTH_LAUNCHER_SCRIPT:-}" ] && return 0
        h="$APP/pi5-touch-home-root"
    fi
    [ -x "$h" ] || return 0
    if [ -n "${PTH_ROOT_HELPER:-}" ]; then
        "$h" fan auto >/dev/null 2>&1 || true
    else
        sudo -n "$h" fan auto >/dev/null 2>&1 || true
    fi
}

cleanup_orphaned_stderr() {
    local f base
    for f in "$CACHE"/.launcher-stderr.*; do
        [ -e "$f" ] || [ -L "$f" ] || continue
        base="${f##*.}"
        case "$base" in
            ''|*[!0-9]*)
                rm -f "$f" 2>/dev/null || true
                ;;
            *)
                if ! kill -0 "$base" 2>/dev/null; then
                    rm -f "$f" 2>/dev/null || true
                fi
                ;;
        esac
    done
}

session_alive() {
    [ "${PTH_WATCHDOG_NO_WAYLAND:-0}" = 1 ] && return 0
    if [ -n "${LABWC_PID:-}" ] && ! kill -0 "$LABWC_PID" 2>/dev/null; then
        return 1
    fi
    local rt="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    local wd="${WAYLAND_DISPLAY:-wayland-0}"
    [ -S "$rt/$wd" ]
}

wait_session_exit() {
    local max_tenths="${1:-$SESSION_WAIT_TENTHS}"
    local i=0
    while [ "$i" -lt "$max_tenths" ]; do
        session_alive || return 0
        sleep 0.1
        i=$((i + 1))
    done
    session_alive || return 0
    return 1
}

stream_stderr() {
    local flag="$1"
    local max_lines="$STDERR_TAIL_LINES"
    local line_no=0 last_match=-1 line
    while IFS= read -r line || [ -n "$line" ]; do
        printf '%s\n' "$line" >&2
        line_no=$((line_no + 1))
        case "$line" in
            *"Lost connection to Wayland compositor"*)
                last_match=$line_no
                ;;
        esac
    done
    if [ "$last_match" -gt 0 ] && [ $((line_no - last_match)) -lt "$max_lines" ]; then
        : > "$flag" 2>/dev/null || true
    fi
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
    if printf '%s\n' "$1" 2>/dev/null > "$tmp" && mv -f "$tmp" "$CRASH_FILE" 2>/dev/null; then return 0; fi
    rm -f "$tmp" 2>/dev/null
    # Tele lemezen írni nem lehet, törölni igen: a hiányzó számláló 0-nak számít
    if [ "$1" = 0 ]; then rm -f "$CRASH_FILE" 2>/dev/null; fi
    return 0
}

log_err() {
    printf -- '--- %s (watchdog pid %s)\n%s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$$" "$1" >> "$ERR_LOG" 2>/dev/null || true
}

consume_planned_restart() {
    [ -f "$PLANNED_RESTART_FILE" ] || return 1
    local ts now age
    ts="$(head -n1 "$PLANNED_RESTART_FILE" 2>/dev/null | tr -d ' \t\r\n')"
    rm -f "$PLANNED_RESTART_FILE" 2>/dev/null || true
    case "$ts" in
        ''|*[!0-9]*) return 1 ;;
    esac
    now="$(date +%s)"
    age=$((now - ts))
    [ "$age" -ge -5 ] && [ "$age" -le 30 ]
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

# Belső hiba (nem Python-kivétel és nem kért leállítás) videokártyás rajzolásnál: a következő
# indulás processzorral rajzol. 129/130/137/143 = HUP, INT, KILL, TERM: kívülről állították le.
note_render_crash() {
    local rc="$1" lost="$2"
    case "$rc" in
        129|130|137|143) [ "$lost" -eq 1 ] || return 0 ;;
        *) [ "$rc" -gt 128 ] || [ "$lost" -eq 1 ] || return 0 ;;
    esac
    if "$PY" "$RENDER_PY" crashed "$rc" >/dev/null 2>&1; then
        log_err "launcher-watchdog: összeomlás videokártyás rajzolás közben (rc=$rc), a következő indulás processzorral rajzol"
    fi
    return 0
}

run_once() {
    session_alive || return 0
    local crashes
    crashes="$(read_crashes)"
    if [ "$crashes" -ge "$MAX_FAILS" ]; then
        restore_fan_auto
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

    # A biztonságos mód előtti utolsó próba a biztosan működő, processzoros rajzolóval megy
    if [ "$crashes" -gt 0 ] && [ "$((crashes + 1))" -ge "$MAX_FAILS" ]; then
        export PTH_RENDER_CPU=1
    else
        unset PTH_RENDER_CPU
    fi

    local t0 t1 dt rc after err_fifo err_flag reader_pid="" wayland_lost=0 wait_i=0
    err_fifo="$CACHE/.launcher-stderr.fifo.$$"
    err_flag="$CACHE/.launcher-stderr.flag.$$"
    rm -f "$err_fifo" "$err_flag" 2>/dev/null || true
    t0="$(mono_sec)"
    if mkfifo -m 600 "$err_fifo" 2>/dev/null; then
        ACTIVE_FIFO="$err_fifo"
        ACTIVE_FLAG="$err_flag"
        stream_stderr "$err_flag" < "$err_fifo" &
        reader_pid=$!
        ACTIVE_READER_PID="$reader_pid"
        GTK_A11Y=none "$PY" "$LAUNCHER_PY" 2>"$err_fifo"
        rc=$?
        t1="$(mono_sec)"
        wait_i=0
        while kill -0 "$reader_pid" 2>/dev/null && [ "$wait_i" -lt 20 ]; do
            sleep 0.05
            wait_i=$((wait_i + 1))
        done
        if kill -0 "$reader_pid" 2>/dev/null; then
            kill "$reader_pid" 2>/dev/null || true
        fi
        wait "$reader_pid" 2>/dev/null || true
        ACTIVE_READER_PID=""
        [ -f "$err_flag" ] && wayland_lost=1
        rm -f "$err_fifo" "$err_flag" 2>/dev/null || true
        ACTIVE_FIFO=""
        ACTIVE_FLAG=""
    else
        GTK_A11Y=none "$PY" "$LAUNCHER_PY"
        rc=$?
        t1="$(mono_sec)"
    fi
    dt=$((t1 - t0))
    [ "$dt" -lt 0 ] && dt=0
    restore_fan_auto

    session_alive || return 0
    # Wayland-kapcsolatvesztéskor várjunk legfeljebb 3 mp-et, hátha a session tényleg leáll.
    if [ "$wayland_lost" -eq 1 ]; then
        if wait_session_exit "$SESSION_WAIT_TENTHS"; then
            return 0
        fi
    fi
    # Kameravideó közbeni összeomlás: a biztonságos mód ne induljon el és a rajzoló se tiltson le;
    # a jelzőfájl marad, hogy a következő indulás kikapcsolja a videót a következő frissítésig.
    if [ -f "$CAM_VIDEO_ACTIVE_FILE" ] && [ "$rc" -ne 0 ]; then
        log_err "launcher-watchdog: összeomlás kameravideó közben (rc=$rc), a videó a következő frissítésig kikapcsol"
        return 1
    fi
    note_render_crash "$rc" "$wayland_lost"
    after="$(read_crashes)"
    if [ "$wayland_lost" -eq 0 ] && { [ "$rc" -eq 143 ] || [ "$rc" -eq 0 ]; }; then
        if consume_planned_restart; then
            return 1
        fi
    fi
    if [ "$wayland_lost" -eq 0 ] && [ "$rc" -eq 143 ] && [ "$dt" -ge "$STABLE_SEC" ]; then
        return 1
    fi
    if [ "$rc" -ne 0 ] || [ "$dt" -lt "$STABLE_SEC" ]; then
        local next=$((after + 1))
        write_crashes "$next"
        if [ "$wayland_lost" -eq 1 ]; then
            log_err "launcher leállt Wayland-kapcsolatvesztéssel, de a session még él (rc=$rc, futási idő=${dt}s, sikertelen sorozat=$next/$MAX_FAILS)"
        else
            log_err "launcher leállt (rc=$rc, futási idő=${dt}s, sikertelen sorozat=$next/$MAX_FAILS)"
        fi
    elif [ "$wayland_lost" -eq 1 ]; then
        log_err "launcher leállt Wayland-kapcsolatvesztéssel, de a session még él (rc=$rc, futási idő=${dt}s, újraindítás)"
    fi
    return 1
}

MODE="${1:---once}"
case "$MODE" in
    --once)
        cleanup_orphaned_stderr
        run_once
        exit $?
        ;;
    --loop)
        cleanup_orphaned_stderr
        while session_alive; do
            run_once && break
            session_alive || break
            sleep "${PTH_WATCHDOG_LOOP_SLEEP:-1}"
        done
        exit 0
        ;;
    *)
        echo "Használat: $0 --once | --loop" >&2
        exit 64
        ;;
esac
