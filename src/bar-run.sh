#!/bin/bash
# Pi5 Touch Home – az alsó sáv felügyelője: a saját sávot (bar.py) tartja életben, vagy ha az nem megy, a tartalékot (waybar).
# A systemd felhasználói szolgáltatása indítja (pi5-touch-home-bar.service), annak híján a labwc autostart.
#
# Tartalék: ha a saját sáv 5 mp-en belül háromszor vagy 2 percen belül ötször leállt (ehhez a változathoz, a gép
# újraindításáig), ha a Beállítások › Fejlesztői kéri, vagy ha a telepített Kezdőlap régebbi, és nem ismeri a saját sávot (visszaállítás után).
set -u
APP="${PTH_APP_DIR:-/opt/pi5-touch-home}"
RT="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/pi5-touch-home"
CFG="$HOME/.config/pi5-touch-home"
mkdir -p "$RT" && chmod 700 "$RT"
exec 9> "$RT/bar-run.lock"
flock -n 9 || exit 0

alive() { [ -z "${LABWC_PID:-}" ] || kill -0 "$LABWC_PID" 2>/dev/null; }
version() { cat "$APP/VERSION" 2>/dev/null || echo "?"; }

own_wanted() {
    if ! { [ -f "$APP/bar.py" ] && grep -q '^import bar_link' "$APP/launcher.py"; } 2>/dev/null; then return 1; fi
    if grep -Eq '"bar_waybar"[[:space:]]*:[[:space:]]*true' "$CFG/settings.json" 2>/dev/null; then return 1; fi
    ! { [ -f "$RT/bar-fallback" ] && [ "$(cat "$RT/bar-fallback")" = "$(version)" ]; }
}

give_up() {     # a kilépési kóddal és a leállások leírásával
    version > "$RT/bar-fallback"
    echo "a saját sáv $2 leállt (kód: $1), a tartalék sáv indul" >&2
    python3 "$APP/event_log.py" --emit bar fallback bar-run ok=false rc="$1" 9>&- >/dev/null 2>&1 || true
}

run_waybar() {
    local w="$CFG/waybar"
    [ -f "$w/config.jsonc" ] || w="$APP/waybar"
    python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import display; display.stop_foreign_waybars()' "$APP" 9>&- >/dev/null 2>&1 || true
    waybar -c "$w/config.jsonc" -s "$w/style.css" 9>&- >/dev/null 2>&1
}

stops=()
wait_s=2
while alive; do
    if own_wanted; then
        echo own > "$RT/bar-mode"
        python3 "$APP/bar.py" 9>&-
        rc=$?
        alive || break
        if [ "$rc" = 0 ]; then stops=(); continue; fi       # maga kérte az újraindítást vagy a váltást
        stops+=("$(date +%s%3N)")
        [ "${#stops[@]}" -gt 5 ] && stops=("${stops[@]:1}")
        n=${#stops[@]}
        why=""
        if [ "$n" -ge 3 ] && [ $((stops[n - 1] - stops[n - 3])) -le 5000 ]; then why="5 mp-en belül háromszor"
        elif [ "$n" -ge 5 ] && [ $((stops[n - 1] - stops[n - 5])) -le 120000 ]; then why="2 percen belül ötször"; fi
        if [ -n "$why" ]; then stops=(); give_up "$rc" "$why"; fi
    else
        echo waybar > "$RT/bar-mode"
        t0=$(date +%s)
        run_waybar
        alive || break
        own_wanted && continue
        [ $(($(date +%s) - t0)) -ge 30 ] && wait_s=2
        sleep "$wait_s"
        wait_s=$((wait_s * 2 > 60 ? 60 : wait_s * 2))
    fi
done
