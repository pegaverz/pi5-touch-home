#!/bin/bash
# A pi5-touch-home-root órajel-logikájának próbája a Pi-n, root NÉLKÜL, a valódi rendszer érintése nélkül.
set -u
T=$HOME/.cache/pi5-touch-home-test/clock; rm -rf "$T"; mkdir -p "$T/state" "$T/pol/policy0"
printf '[all]\narm_freq=2000\nusb_max_current_enable=1\n' > "$T/config.txt"
echo 2000000 > "$T/pol/policy0/scaling_max_freq"
cat > "$T/vc" <<VC
#!/bin/sh
k=\$2; v=\$(tr -d '\r' < "$T/config.txt" | sed -n "s/^\$k=//p" | tail -n1)
case \$k in arm_freq) d=2400;; v3d_freq) d=960;; *) d=0;; esac
echo "\$k=\${v:-\$d}"
VC
chmod +x "$T/vc"
ROOT_SRC="$(dirname "$0")/src/pi5-touch-home-root"
[ -f "$ROOT_SRC" ] || ROOT_SRC="$(dirname "$0")/../src/pi5-touch-home-root"
[ -f "$ROOT_SRC" ] || ROOT_SRC="$(dirname "$0")/pi5-touch-home-root"
FWCFG_SRC="$(cd "$(dirname "$ROOT_SRC")" && pwd)/pth_fwcfg.py"
sed -e "s#^FW=.*#FW=$T/config.txt#" -e "s#^FWCFG=.*#FWCFG=$FWCFG_SRC#" -e "s#^STATE=.*#STATE=$T/state#" -e "s#^VC=.*#VC=$T/vc#" \
    -e "s#/sys/devices/system/cpu/cpufreq/policy#$T/pol/policy#" \
    -e "s#systemctl --no-block reboot#echo ÚJRAINDÍTÁS#" -e "s#install -d -m 755#mkdir -p#" \
    "$ROOT_SRC" > "$T/rt"
R="bash $T/rt"
FAIL=0
cfg() { tr -d '\r' < "$T/config.txt" | grep -E '^(arm_freq|v3d_freq|over_voltage_delta|usb_max_current_enable)=' | tr '\n' ' '; }
step() {
    local d="$1" want="$2"; shift 2
    out="$($R "$@" 2>&1)"; rc=$?
    # shellcheck disable=SC2015  # az ok/bad/st= ág nem bukhat el, így az A && B || C itt if-then-else
    [ "$rc" = "$want" ] && st=OK || { st="HIBA (rc=$rc, várt $want)"; FAIL=1; }
    printf '%-46s %s | %s| %s\n' "$d" "$st" "$(cfg)" "$out"
}
check() { if eval "$1"; then echo "   ✓ $2"; else echo "   ✗ $2"; FAIL=1; fi; }

step "clock cpu 2200 (ugrás)" 3 clock cpu 2200
check "grep -qx cpu_verified=2000 $T/state/clock && grep -qx gpu_verified=960 $T/state/clock" "kezdő: cpu 2000, gpu 960 bevált"
step "clock cpu 2700 (nincs a listán)" 64 clock cpu 2700
step "clock cpu 2100 (próba)" 0 clock cpu 2100
check "[ -f $T/state/clock-trial ]" "próba fájl"
step "clock cpu 1800 próba közben" 3 clock cpu 1800
step "clock shutdown (újraindítás előtt, n=0)" 0 clock shutdown
step "clock boot (n=1)" 0 clock boot
step "clock ok cpu 62 4.83" 0 clock ok cpu 62 4.83
check "grep -qx cpu_verified=2100 $T/state/clock && grep -q '^res_cpu_2100=62/4.83/' $T/state/clock" "2100 bevált, eredmény"
step "clock cpu 1800 (le, közvetlen)" 0 clock cpu 1800
check "[ ! -f $T/state/clock-trial ]" "lefelé nincs próba"
step "clock cpu 2100 (bevált, közvetlen)" 0 clock cpu 2100
check "[ ! -f $T/state/clock-trial ]" "bevált értékre nincs próba"
step "clock cpu 2100 (már ennyi)" 0 clock cpu 2100
sed -i 's/^cpu_verified=.*/cpu_verified=2400/' "$T/state/clock"
step "clock cpu 2400 (bevált, közvetlen)" 0 clock cpu 2400
step "clock cpu 2500 (próba, ovd 0)" 0 clock cpu 2500
step "clock fail cpu load" 0 clock fail cpu load
check "grep -qx ovd_2500=12500 $T/state/clock" "ovd_2500=12500 a következő próbára"
check "! tr -d '\r' < $T/config.txt | grep -q '^over_voltage_delta='" "vissza 2400, ovd sor nincs"
check "grep -qx 2400000 $T/pol/policy0/scaling_max_freq" "Linux plafon azonnal 2400"
echo "   üzenet: $(cat "$T/state/clock-message")"
step "clock cpu 2500 (újra, +12,5 mV)" 0 clock cpu 2500
step "clock boot (n=1)" 0 clock boot
step "clock boot (n=2 → vissza + reboot)" 0 clock boot
check "grep -qx ovd_2500=25000 $T/state/clock" "ovd_2500=25000 (újraindult)"
echo "   üzenet: $(cat "$T/state/clock-message")"
step "clock cpu 2500 + ok cpu 71 4.81" 0 clock cpu 2500
step "clock ok cpu 71 4.81" 0 clock ok cpu 71 4.81
step "clock cpu 2600 (próba, ovd a 2500-é)" 0 clock cpu 2600
check "tr -d '\r' < $T/config.txt | grep -qx over_voltage_delta=25000" "2600 próba a 2500 feszültségével (25000)"
step "clock fail cpu voltage (nem emel)" 0 clock fail cpu voltage
check "! grep -q '^ovd_2600=' $T/state/clock" "feszültségesésnél nincs emelés"
step "clock cpu 2600 (újra) + abort" 0 clock cpu 2600
step "clock abort" 0 clock abort
step "clock gpu 1060 (ugrás)" 3 clock gpu 1060
step "clock gpu 1010 (próba)" 0 clock gpu 1010
step "clock ok gpu 55 4.84" 0 clock ok gpu 55 4.84
step "clock gpu 960 (gyári: sor törlése)" 0 clock gpu 960
step "clock fail cpu rossz-ok" 64 clock fail cpu valami
step "clock cpu '2100;reboot'" 64 clock cpu '2100;reboot'
check "tr -d '\r' < $T/config.txt | grep -qx usb_max_current_enable=1" "usb_max_current_enable=1 megmaradt"
check "[ -f $T/config.txt.pi5-touch-home-backup ]" "mentés készült"
echo "--- CRLF config.txt"
printf '[all]\r\narm_freq=2000\r\n[pi4]\r\nx=1\r\n[all]\r\nusb_max_current_enable=1\r\n' > "$T/config.txt"
rm -f "$T/state/"*
step "CRLF: clock cpu 2100" 0 clock cpu 2100
cat -A "$T/config.txt" | tr '\n' ' '; echo
check "printf '[all]\r\narm_freq=2100\r\n[pi4]\r\nx=1\r\n[all]\r\nusb_max_current_enable=1\r\n' | cmp -s - $T/config.txt" "CRLF megmaradt, csak az arm_freq változott"
check "[ -f $T/config.txt.pi5-touch-home-orig ]" "eredeti mentés (.pi5-touch-home-orig)"
echo "--- psu non_official: [cm4] szekció a végén"
printf '[all]\narm_freq=2000\n[cm4]\ndtoverlay=dwc2\n' > "$T/config.txt"
step "psu non_official" 0 psu non_official
check "[ \"\$(python3 $FWCFG_SRC usb-status $T/config.txt)\" = effective ]" "usb_max_current_enable=1 érvényes ([all] alá került)"
check "[ \"\$(tr -d '\r' < $T/config.txt | tail -n2 | tr '\n' ' ')\" = '[all] usb_max_current_enable=1 ' ]" "a végére: [all] + usb sor"
step "psu non_official (újra: nem ír)" 0 psu non_official
check "[ \"\$(grep -c usb_max_current_enable $T/config.txt)\" = 1 ]" "nincs duplikált sor"
step "psu official (nem töröl)" 0 psu official
check "tr -d '\r' < $T/config.txt | grep -qx usb_max_current_enable=1" "official után is megmaradt"
echo "--- usb sor [pi4] alatt (nem érvényes) + órajel írás"
printf '[all]\narm_freq=2000\n[pi4]\nusb_max_current_enable=1\n' > "$T/config.txt"
rm -f "$T/state/"*
step "clock cpu 2100" 0 clock cpu 2100
check "grep -qx usb_max_current_enable=1 $T/config.txt" "a [pi4] alatti usb sor is megmaradt"
echo; [ "$FAIL" = 0 ] && echo "MINDEN RENDBEN" || echo "VOLT HIBA"
exit "$FAIL"
