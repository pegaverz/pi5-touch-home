#!/bin/bash
# Homokozó teszt a 3. körhöz (root-biztonság): symlink-védelem, útvonal-ellenőrzés,
# csempe- és rc.xml-injekció, csomagnév-minta, vcgencmd alparancsok, időzóna.
# Root nélkül fut; az élő rendszert nem érinti.
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
if [ -f "$HERE/src/pi5-touch-home-root" ]; then
    S="$HERE/src"; R="$HERE"
elif [ -f "$HERE/../src/pi5-touch-home-root" ]; then
    S="$(cd "$HERE/../src" && pwd)"; R="$(cd "$HERE/.." && pwd)"
else
    echo "Nem található a src/ mappa" >&2; exit 1
fi
ROOT="$S/pi5-touch-home-root"
C="$R/config.sh"

T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
PASS=0; FAIL=0
ok() { PASS=$((PASS + 1)); echo "  OK: $1"; }
bad() { FAIL=$((FAIL + 1)); echo "  HIBA: $1" >&2; }
check() { if eval "$1"; then ok "$2"; else bad "$2"; fi; }
# A root segéd egy függvénye (vagy változója) külön betölthető fájlba
extract_fn() { sed -n "/^$2() {/,/^}/p" "$1"; }

echo "== 3.2 Symlink-védelem: írás a felhasználó jogán, chown csak -h =="
check "! grep -nE '(^|[^-])chown [^-]' '$C' '$ROOT' | grep -v 'chown -h' | grep -q ." "nincs -h nélküli chown (config.sh, root segéd)"
check "! grep -nE 'install -d -o \"\\\$U' '$C' '$ROOT' | grep -q ." "nincs rootként, symlinket követő install -d -o a felhasználói mappában"
check "grep -q 'user_put \"\$APPDIR/\$id.desktop\"' '$C' && grep -q 'user_put \"\$U\" \"\$APPDIR/\$app_id.desktop\"' '$ROOT'" ".desktop írás a felhasználó jogán"
check "grep -q 'errors-old.log\" < \"\$ERR_TMP\"' '$C'" "errors-old.log a felhasználó jogán"
{ extract_fn "$ROOT" as_user; extract_fn "$ROOT" user_put; } > "$T/up.sh"
mkdir -p "$T/u"
( . "$T/up.sh"; printf 'a\nb\n' | user_put "$(id -un)" "$T/u/f.desktop" 644 )
check "[ \"\$(cat '$T/u/f.desktop')\" = \"\$(printf 'a\\nb')\" ] && [ \"\$(stat -c %a '$T/u/f.desktop')\" = 644 ] && [ -z \"\$(ls '$T/u' | grep -v '^f.desktop\$')\" ]" "user_put: teljes tartalom, 644, nincs maradék ideiglenes fájl"

echo "== 3.3 android-mount: kanonikus útvonal, symlink-tiltás, mountinfo egyezés =="
{ extract_fn "$ROOT" home_path; echo "MOUNTINFO=$T/mountinfo"; extract_fn "$ROOT" mounted_at; } > "$T/hp.sh"
H="$T/home/u1"
mkdir -p "$H/Könyvtár" "$H/.local/share/waydroid/data/media/0" "$T/evil"
HC="$(realpath "$H")"
OUT="$(. "$T/hp.sh"; home_path "$H" ".local/share/waydroid/data/media/0/Könyvtár")"; rc=$?
check "[ $rc -eq 0 ] && [ \"\$OUT\" = '$HC/.local/share/waydroid/data/media/0/Könyvtár' ]" "rendes útvonal: kanonikus alak (nem létező végponttal is)"
mv "$H/.local/share/waydroid/data" "$T/data-real"; ln -s "$T/evil" "$H/.local/share/waydroid/data"
( . "$T/hp.sh"; home_path "$H" ".local/share/waydroid/data/media/0" ) >/dev/null; rc=$?
check "[ $rc -ne 0 ]" "symlinkre cserélt köztes mappa elutasítva"
rm "$H/.local/share/waydroid/data"; mv "$T/data-real" "$H/.local/share/waydroid/data"
mv "$H/Könyvtár" "$T/lib-real"; ln -s /etc "$H/Könyvtár"
( . "$T/hp.sh"; home_path "$H" "Könyvtár" ) >/dev/null; rc=$?
check "[ $rc -ne 0 ]" "symlink Könyvtár (/etc) elutasítva"
( . "$T/hp.sh"; home_path "$H" "a/../Könyvtár" ) >/dev/null; rc=$?
check "[ $rc -ne 0 ]" "'..' komponens elutasítva"
cat > "$T/mountinfo" <<EOF
851 50 8:2 /home/u1/Könyvtár $HC/.local/share/waydroid/data/media/0/Könyvtár rw,relatime,idmapped shared:1 - ext4 /dev/sda2 rw
852 50 8:2 / /mnt/sz\\040koz rw shared:1 - ext4 /dev/sda2 rw
EOF
check "( . '$T/hp.sh'; mounted_at '$HC/.local/share/waydroid/data/media/0/Könyvtár' )" "mountinfo: pontos egyezés"
check "! ( . '$T/hp.sh'; mounted_at '$HC/.local/share/waydroid/data/media/0' )" "mountinfo: előtag nem számít egyezésnek"
check "( . '$T/hp.sh'; mounted_at '/mnt/sz koz' )" "mountinfo: \\\\040 (szóköz) visszafejtve"

echo
echo "Eredmény: $PASS OK, $FAIL HIBA"
[ "$FAIL" -eq 0 ]
