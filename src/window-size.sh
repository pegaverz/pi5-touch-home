#!/bin/sh
# A fejléc méretgombja és a duplakoppintás (rc.xml): a futó felületnek szól, az mozgással vált (window_motion.py).
# Ha a felület épp nem fut, az ablakkezelő azonnal vált.
f="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/pi5-touch-home/window-size"
if [ -p "$f" ] && read -r pid < "$f.pid" && kill -0 "$pid" 2>/dev/null; then
    echo size 1<> "$f"
else
    exec wtype -M logo -M ctrl -M alt -k t -m alt -m ctrl -m logo
fi
