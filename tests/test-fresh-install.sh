#!/bin/bash
# test-fresh-install.sh – friss telepítés próbája egy ELDOBHATÓ Debian 13 arm64 konténerben (root):
# a packages.txt minden csomagja feltelepül, a felület minden Python-modulja betöltődik, és a
# kivezetett csomagok valódi apt-tal kerülnek le (vagy maradnak, ha más kéri / a gazda tette fel).
# Valódi gépen nem indul el. A CI-ben: .github/workflows/fresh-install.yml
set -uo pipefail
if [ "${PTH_FRESH_CONTAINER:-0}" != 1 ] || grep -qa Raspberry /proc/device-tree/model 2>/dev/null; then
    echo "Csak eldobható konténerben futtatható (PTH_FRESH_CONTAINER=1)." >&2; exit 64
fi
R="$(cd "$(dirname "$0")/.." && pwd)"
export DEBIAN_FRONTEND=noninteractive
FAILS=0
check() { if eval "$1"; then echo "  OK: $2"; else echo "  HIBA: $2"; FAILS=$((FAILS + 1)); fi; }
has() { [ "$(dpkg-query -W -f='${Status}' "$1" 2>/dev/null)" = "install ok installed" ]; }
ours() { apt-get -o DPkg::Lock::Timeout=900 -y install "$@" > /tmp/apt.log 2>&1 || { tail -n 30 /tmp/apt.log; return 1; }; }
retire() { python3 "$R/src/retire_packages.py" "$@" --retired "$R/packages-retired.txt" --packages "$R/packages.txt" --record /tmp/record; }

echo "== 1. Tárolók (Raspberry Pi OS, Waydroid)"
apt-get update -qq && apt-get install -y -qq --no-install-recommends ca-certificates curl python3 > /dev/null || exit 1
KR=raspberrypi-archive-keyring_2025.1+rpt1_all.deb
curl -fsSL "https://archive.raspberrypi.com/debian/pool/main/r/raspberrypi-archive-keyring/$KR" -o "/tmp/$KR" &&
    echo "2e727149d7acb8cc7f604e66d0049161039c8aa1eaf1175e54f9e69d963d60e4  /tmp/$KR" | sha256sum -c --quiet &&
    dpkg -i "/tmp/$KR" > /dev/null || exit 1
echo "deb [signed-by=/usr/share/keyrings/raspberrypi-archive-keyring.pgp] http://archive.raspberrypi.com/debian/ trixie main" > /etc/apt/sources.list.d/rpi.list
# A Raspberry Pi OS alapból ezeket a részeket is engedi (a fonts-ubuntu a non-free-ben van)
sed -i 's/^Components: main$/Components: main contrib non-free non-free-firmware/' /etc/apt/sources.list.d/debian.sources
warn() { echo "!! $*"; }
# shellcheck disable=SC1090  # a setup.sh saját függvényei
. <(sed -n '/^retry_net() {/,/^}/p; /^setup_waydroid_repo() {/,/^}/p' "$R/setup.sh")
setup_waydroid_repo /usr/share/keyrings/waydroid.gpg /etc/apt/sources.list.d/waydroid.sources || exit 1
apt-get update -qq || exit 1

echo "== 2. A teljes csomaglista"
PKGS="$(awk '{sub(/#.*/, ""); if ($1 != "") print $1}' "$R/packages.txt")"
# shellcheck disable=SC2086  # csomagnevek
ours $PKGS xdg-desktop-portal-gnome- || exit 1
MISS=""; for p in $PKGS; do has "$p" || MISS="$MISS $p"; done
check "[ -z '$MISS' ]" "minden csomag fent van${MISS:+ – hiányzik:$MISS}"
echo "  a kivezetettek közül más csomaggal érkezett: $(for p in bindfs dmz-cursor-theme gir1.2-gtk-3.0; do has "$p" && printf '%s ' "$p"; done)"
check "grep -qx 'Inherits=Adwaita' /usr/share/icons/default/index.theme && [ -s /usr/share/icons/Adwaita/cursors/default ]" "az alapértelmezett egérmutató az Adwaita"
check "[ -n \"\$(fc-list ':lang=hu' family | grep 'Inter Variable')\" ]" "az Inter tudja a magyar ékezeteket"

echo "== 3. A felület Python-moduljai (fej nélküli labwc alatt)"
export XDG_RUNTIME_DIR=/tmp/run HOME=/tmp/home GSK_RENDERER=cairo
mkdir -p "$HOME"; install -d -m 700 "$XDG_RUNTIME_DIR"
WLR_BACKENDS=headless WLR_RENDERER=pixman WLR_LIBINPUT_NO_DEVICES=1 labwc > /tmp/labwc.log 2>&1 &
LABWC=$!
for _ in $(seq 50); do [ -S "$XDG_RUNTIME_DIR/wayland-0" ] && break; sleep 0.2; done
check "[ -S '$XDG_RUNTIME_DIR/wayland-0' ]" "a labwc elindul"
export WAYLAND_DISPLAY=wayland-0 GDK_BACKEND=wayland
BAD=""; N=0
for f in "$R"/src/*.py; do
    m="$(basename "$f" .py)"; N=$((N + 1))
    PYTHONPATH="$R/src" timeout 30 python3 -B -c "import importlib, sys; importlib.import_module(sys.argv[1])" "$m" > "/tmp/imp" 2>&1 < /dev/null ||
        { BAD="$BAD $m"; echo "  -- $m:"; tail -n 3 /tmp/imp; }
done
check "[ -z '$BAD' ]" "mind a $N modul betöltődik${BAD:+ – hibás:$BAD}"
kill "$LABWC" 2>/dev/null

echo "== 4. Kivezetés valódi apt-tal"
ours bindfs dmz-cursor-theme gir1.2-gtk-3.0 waydroid || exit 1
before="$(dpkg-query -W -f='${Package}\n' | sort)"
python3 - <<'PY' &
import fcntl, time
f = open("/var/lib/dpkg/lock-frontend", "w")
fcntl.lockf(f, fcntl.LOCK_EX)
time.sleep(8)
PY
LOCKER=$!
sleep 1
sed 's/^LOCK_WAIT_S = .*/LOCK_WAIT_S = 1/' "$R/src/retire_packages.py" > /tmp/retire_short.py
OUT="$(python3 /tmp/retire_short.py run --retired "$R/packages-retired.txt" --packages "$R/packages.txt" --record /tmp/record)"; rc=$?
echo "$OUT"
check "[ $rc = 0 ] && has bindfs && echo \"\$OUT\" | grep -q '^bindfs: a csomagkezelő foglalt'" "zárolt csomagkezelő: minden fent marad, a kód 0"
wait "$LOCKER"
OUT="$(retire run)"; echo "$OUT"
check "! has bindfs && ! has dmz-cursor-theme" "a zár után lekerül a bindfs és a dmz-cursor-theme"
check "has gir1.2-gtk-3.0 && has waydroid && echo \"\$OUT\" | grep -q '^gir1.2-gtk-3.0: más csomag használja'" "a Waydroidnak kellő csomag marad"
gone="$(comm -23 <(echo "$before") <(dpkg-query -W -f='${Package}\n' | sort) | tr '\n' ' ')"
check "[ '$gone' = 'bindfs dmz-cursor-theme ' ]" "más nem került le ($gone)"
LINES_BEFORE="$(wc -l < /var/log/apt/history.log)"
retire run > /dev/null
check "[ '$LINES_BEFORE' = \"\$(wc -l < /var/log/apt/history.log)\" ]" "a második futás nem nyúl semmihez"
apt-get -y install bindfs > /dev/null 2>&1
OUT="$(retire run)"
check "has bindfs && echo \"\$OUT\" | grep -q '^bindfs: nem a telepítőnk tette fel'" "a gazda csomagja marad"

echo; [ "$FAILS" = 0 ] && echo "Minden rendben" || echo "$FAILS hiba"
[ "$FAILS" = 0 ]
