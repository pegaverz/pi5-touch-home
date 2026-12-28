#!/bin/bash
# A launcher próbaidő-őrének próbája a Pi-n (fej nélkül, root NÉLKÜL):
# Nincs a CI-ben: fej nélküli labwc és a Pi vcgencmd parancsa kell hozzá.
#   test-trial.sh                          → mindkét eset (trial-ok.png, trial-fail.png)
#   test-trial.sh kep.png "sleep 4" [ok]   → sikeres próba (bevált)
#   test-trial.sh kep.png "false"  [fail]  → a terhelésteszt hibát jelez → vissza
# A várt kimenet (ok / fail) a 3. paraméter; ha hiányzik: "false" → fail, más → ok.
# Kilépési kód: 0 = minden rendben, 1 = volt hiba. Utolsó sor: „Eredmény: N OK, M HIBA”.
set -euo pipefail
[ -n "${PTH_PROBE:-}" ] || exec python3 "$(dirname "$0")/probe.py" -- bash "$0" "$@"
K=$HOME/.cache/pi5-touch-home-test; T=$K/trial
PASS=0; FAIL=0
ok() { PASS=$((PASS + 1)); echo "  OK: $1"; }
bad() { FAIL=$((FAIL + 1)); echo "  HIBA: $1"; }
check() { if eval "$1"; then ok "$2"; else bad "$2"; fi; }

V=vcgencmd
$V get_throttled >/dev/null 2>&1 || V="sudo -n /opt/pi5-touch-home/pi5-touch-home-root vcgencmd"
$V get_throttled >/dev/null 2>&1 || V="sudo -n /usr/bin/vcgencmd"   # régi (3.8 előtti) telepítés
RUN=$($V get_config arm_freq 2>/dev/null | cut -d= -f2 || true)
[[ "$RUN" =~ ^[0-9]+$ ]] || { echo "a futó arm_freq nem olvasható (vcgencmd)" >&2; exit 2; }
PREV=1800
[ "$RUN" != "$PREV" ] || PREV=1500   # a visszaállás látszódjon

one() {
    local out="$1" load="$2" expect="$3"
    echo "== próbaidő: terhelés '$load' → várt: $expect =="
    rm -rf "$T"; mkdir -p "$T/state" "$T/pol/policy0"
    echo 2000000 > "$T/pol/policy0/scaling_max_freq"
    printf '[all]\narm_freq=%s\nusb_max_current_enable=1\n' "$RUN" > "$T/config.txt"
    # shellcheck disable=SC2016  # szándékosan szó szerinti: a mintában a $ betű szerint értendő
    printf '#!/bin/sh\necho "$2=%s"\n' "$RUN" > "$T/vc"; chmod +x "$T/vc"
    sed -e "s#^FW=.*#FW=$T/config.txt#" -e "s#^FWCFG=.*#FWCFG=$K/src/pth_fwcfg.py#" -e "s#^STATE=.*#STATE=$T/state#" -e "s#^VC=.*#VC=$T/vc#" \
        -e "s#/sys/devices/system/cpu/cpufreq/policy#$T/pol/policy#" -e "s#install -d -m 755#mkdir -p#" \
        -e "s#systemctl --no-block reboot#echo ÚJRAINDÍTÁS#" "$K/src/pi5-touch-home-root" > "$T/rt"
    printf 'cpu_verified=%s\ngpu_verified=960\n' "$PREV" > "$T/state/clock"
    printf 'type=cpu\nnew=%s\nprev=%s\nprev_ovd=0\nnew_ovd=0\nn=1\n' "$RUN" "$PREV" > "$T/state/clock-trial"
    rm -f "$K/home/.cache/pi5-touch-home/clock-trial.json"
    local rc=0
    WAIT=${WAIT:-40} "$K/run-headless.sh" 1920x1080 "$out" PTH_DEMO_PAGE=system PTH_DEMO_CLOCK=x \
        PTH_CLOCK_DIR="$T/state" PTH_FW_CONFIG="$T/config.txt" PTH_ROOT_CMD="bash $T/rt" PTH_TEST_WATCH=1 \
        PTH_TRIAL_SECONDS=25 PTH_LOAD_START=5 PTH_LOAD_CMD="$load" > "$T/headless.out" 2>&1 || rc=$?
    # shellcheck disable=SC2012  # kötött, a program által adott fájlnevek; az időrendhez / listázáshoz ls kell
    echo "   állapot: $(tr '\n' ' ' < "$T/state/clock")| fájlok: $(ls "$T/state" | tr '\n' ' ')"
    echo "   config: $(grep arm_freq "$T/config.txt")  plafon: $(cat "$T/pol/policy0/scaling_max_freq")"
    [ -f "$T/state/clock-message" ] && echo "   üzenet: $(cat "$T/state/clock-message")"
    if [ "$rc" -eq 0 ]; then ok "fej nélküli futás hiba nélkül ($out)"
    else bad "fej nélküli futás (rc=$rc): $(tail -n 5 "$T/headless.out" | tr '\n' ' ')"; fi
    check "[ ! -f '$T/state/clock-trial' ]" "a próba lezárult (nincs clock-trial)"
    check "grep -qx usb_max_current_enable=1 '$T/config.txt'" "usb_max_current_enable=1 megmaradt"
    if [ "$expect" = ok ]; then
        check "grep -qx 'cpu_verified=$RUN' '$T/state/clock'" "bevált: cpu_verified=$RUN"
        check "grep -q '^res_cpu_$RUN=' '$T/state/clock'" "a próba eredménye feljegyezve (res_cpu_$RUN)"
        check "grep -qx 'arm_freq=$RUN' '$T/config.txt'" "config.txt: arm_freq=$RUN maradt"
    else
        check "grep -qx 'cpu_verified=$PREV' '$T/state/clock'" "nem vált be: cpu_verified=$PREV maradt"
        check "grep -qx 'arm_freq=$PREV' '$T/config.txt'" "config.txt: vissza arm_freq=$PREV"
        check "grep -qx '${PREV}000' '$T/pol/policy0/scaling_max_freq'" "Linux plafon azonnal ${PREV} MHz"
        check "[ -s '$T/state/clock-message' ]" "magyar üzenet a visszaállásról"
        check "grep -q 'terhelésteszt (cpu, $RUN MHz): kilépési kód' '$K/launcher.log'" "a launcher a terhelésteszt hibáját naplózta"
    fi
}

if [ "$#" -eq 0 ]; then
    one trial-ok.png "sleep 4" ok
    one trial-fail.png "false" fail
else
    OUT=$1; LOAD=${2:?a terhelés parancsa hiányzik}; EXPECT=${3:-}
    [ -n "$EXPECT" ] || { [ "$LOAD" = false ] && EXPECT=fail || EXPECT=ok; }
    [[ "$EXPECT" =~ ^(ok|fail)$ ]] || { echo "a várt kimenet ok vagy fail lehet" >&2; exit 64; }
    one "$OUT" "$LOAD" "$EXPECT"
fi
echo
echo "Eredmény: $PASS OK, $FAIL HIBA"
[ "$FAIL" -eq 0 ]
