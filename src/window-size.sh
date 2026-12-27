#!/bin/sh
# A fejléc gombjai, a duplakoppintás és az ablakmenü (rc.xml, menu.xml): a futó felületnek szólnak, az mozgással vált
# (window_motion.py). Ha a felület épp nem fut, minden azonnal vált.
#   window-size.sh [size | max | full | split | half left | half right]
f="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/pi5-touch-home/window-size"
if [ -p "$f" ] && read -r pid < "$f.pid" && kill -0 "$pid" 2>/dev/null; then
    echo "${*:-size}" 1<> "$f"
    exit
fi
case "${1:-size}" in
    split | half) exec python3 "$(dirname "$0")/splitter.py" "$@" ;;
    full) key=f ;;
    max) key=m ;;
    *) key=t ;;
esac
exec wtype -M logo -M ctrl -M alt -k "$key" -m alt -m ctrl -m logo
