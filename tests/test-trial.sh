#!/bin/bash
# A launcher próbaidő-őrének próbája a Pi-n (fej nélkül, root NÉLKÜL):
#   test-trial.sh kep.png "sleep 4"   → sikeres próba (bevált)
#   test-trial.sh kep.png "false"     → a terhelésteszt hibát jelez → vissza
set -u
K=$HOME/.cache/pi5-touch-home-test; T=$K/trial; OUT=$1; LOAD=$2
rm -rf "$T"; mkdir -p "$T/state" "$T/pol/policy0"
echo 2000000 > "$T/pol/policy0/scaling_max_freq"
V=vcgencmd; $V get_throttled >/dev/null 2>&1 || V="sudo -n /opt/pi5-touch-home/pi5-touch-home-root vcgencmd"
$V get_throttled >/dev/null 2>&1 || V="sudo -n /usr/bin/vcgencmd"   # régi (3.8 előtti) telepítés
RUN=$($V get_config arm_freq | cut -d= -f2)
printf '[all]\narm_freq=%s\nusb_max_current_enable=1\n' "$RUN" > "$T/config.txt"
printf '#!/bin/sh\necho "$2=%s"\n' "$RUN" > "$T/vc"; chmod +x "$T/vc"
sed -e "s#^FW=.*#FW=$T/config.txt#" -e "s#^FWCFG=.*#FWCFG=$K/src/pth_fwcfg.py#" -e "s#^STATE=.*#STATE=$T/state#" -e "s#^VC=.*#VC=$T/vc#" \
    -e "s#/sys/devices/system/cpu/cpufreq/policy#$T/pol/policy#" -e "s#install -d -m 755#mkdir -p#" \
    -e "s#systemctl --no-block reboot#echo ÚJRAINDÍTÁS#" "$K/src/pi5-touch-home-root" > "$T/rt"
printf 'cpu_verified=1800\ngpu_verified=960\n' > "$T/state/clock"
printf 'type=cpu\nnew=%s\nprev=1800\nprev_ovd=0\nnew_ovd=0\nn=1\n' "$RUN" > "$T/state/clock-trial"
rm -f "$K/home/.cache/pi5-touch-home/clock-trial.json"
WAIT=${WAIT:-40} "$K/run-headless.sh" 1920x1080 "$OUT" PTH_DEMO_PAGE=system PTH_DEMO_CLOCK=x \
    PTH_CLOCK_DIR="$T/state" PTH_FW_CONFIG="$T/config.txt" PTH_ROOT_CMD="bash $T/rt" PTH_TEST_WATCH=1 \
    PTH_TRIAL_SECONDS=25 PTH_LOAD_START=5 PTH_LOAD_CMD="$LOAD" >/dev/null 2>&1
echo "--- állapot ($LOAD):"; cat "$T/state/clock"; ls "$T/state"
echo "config: $(grep arm_freq "$T/config.txt")  plafon: $(cat "$T/pol/policy0/scaling_max_freq")"
cat "$T/state/clock-message" 2>/dev/null; grep -i "terhelésteszt\|Traceback\|Error" "$K/launcher.log" | head -5
