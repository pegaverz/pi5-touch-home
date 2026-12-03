#!/bin/bash
# run-headless.sh WxH kimenet.png [VAR=érték ...] – fej nélküli labwc + waybar + launcher, grim kép
T=$HOME/.cache/pi5-touch-home-test; MODE=$1; OUT=$2; shift 2
H=$T/home; mkdir -p $H/.config/pi5-touch-home $H/.cache/pi5-touch-home
rm -f $H/.config/pi5-touch-home/display.json
cp -n ~/.config/pi5-touch-home/state.json $H/.config/pi5-touch-home/ 2>/dev/null
cp ~/.cache/pi5-touch-home/boots.json $H/.cache/pi5-touch-home/ 2>/dev/null
echo "echo \$WAYLAND_DISPLAY > $T/sock" > $T/cfg/autostart; rm -f $T/sock
env -u WAYLAND_DISPLAY -u DISPLAY WLR_BACKENDS=headless WLR_RENDERER=pixman WLR_LIBINPUT_NO_DEVICES=1 \
    labwc -C $T/cfg > $T/labwc.log 2>&1 &
LP=$!
for i in $(seq 60); do [ -s $T/sock ] && break; sleep 0.1; done
export WAYLAND_DISPLAY=$(cat $T/sock) GSETTINGS_BACKEND=memory
$T/wr/usr/bin/wlr-randr --output HEADLESS-1 --custom-mode $MODE
export HOME=$H PTH_TPL=$T/tpl PTH_WLR_RANDR=$T/wr/usr/bin/wlr-randr PTH_TEST_MODES=1 \
       PTH_DISPLAY=$T/src/display.py PTH_TEST=1
python3 $T/src/display.py apply
[ -n "$PRE" ] && eval "$PRE"
waybar -c $H/.config/pi5-touch-home/waybar/config.jsonc -s $H/.config/pi5-touch-home/waybar/style.css >$T/waybar.log 2>&1 &
WP=$!
env "$@" python3 $T/src/launcher.py > $T/launcher.log 2>&1 &
PP=$!
sleep ${WAIT:-9}
grim $T/$OUT
kill $PP $WP; sleep 0.3; kill $LP; wait 2>/dev/null
grep -E "BOUNDS|Error|Traceback|line [0-9]" -A3 $T/launcher.log | head -30
