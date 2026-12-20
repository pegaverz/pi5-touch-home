#!/bin/bash
# Homokozó teszt a 3. körhöz (root-biztonság): symlink-védelem, útvonal-ellenőrzés,
# csempe- és rc.xml-injekció, csomagnév-minta, vcgencmd alparancsok, időzóna;
# 4.3: a Könyvtár/SSH Androidból rejtett.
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
check "grep -q 'user_put \"\$U\" \"\$APPDIR/\$app_id.desktop\"' '$ROOT'" ".desktop írás a felhasználó jogán"
check "! grep -q '/var/crash' '$C' && grep -q 'user_put \"\$H/.pi5-touch-home-mode\"' '$C'" "nincs apport /var/crash, felhasználói fájlok user_put-tal"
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

echo "== 4.3 Könyvtár/SSH: Androidból rejtett (üres, csak olvasható tmpfs a csatoláson belül) =="
{
    extract_fn "$ROOT" home_path; echo "MOUNTINFO=$T/mi43"; echo "STATE=$T/state43"
    echo "SSH_HIDE_SRC=pi5-touch-home-ssh-hidden"
    extract_fn "$ROOT" mounted_at; extract_fn "$ROOT" ssh_hide_mounts; extract_fn "$ROOT" atomic_put; extract_fn "$ROOT" android_library_status
    extract_fn "$ROOT" android_hide_ssh; extract_fn "$ROOT" android_hide_ssh_or_unmount
    cat <<EOF
# hamis mount / umount: a mountinfo-t írja, a célt a kernelhez hasonlóan symlinken át oldja fel
mount() { local d; d="\$(realpath -e -- "\${@: -1}")" || return 32; [ -f "$T/mount-elsewhere" ] && d="$T/elsewhere"
    echo "mount \$*" >> "$T/log43"; echo "900 851 0:99 / \$d ro,nosuid - tmpfs pi5-touch-home-ssh-hidden ro,size=4k,mode=555" >> "$T/mi43"; }
umount() { local d="\${@: -1}"; echo "umount \$*" >> "$T/log43"
    awk -v d="\$d" '\$5 != d' "$T/mi43" > "$T/mi43.n"; mv -f "$T/mi43.n" "$T/mi43"; }
EOF
} > "$T/h43.sh"
L43="$T/h43/Könyvtár"; TG43="$T/h43/media0/Könyvtár"
mkdir -p "$L43/SSH" "$L43/Képek" "$TG43/SSH" "$TG43/Képek" "$T/elsewhere" "$T/state43"
L43="$(realpath "$L43")"; TG43="$(realpath "$TG43")"
echo "851 50 8:2 /home/u/Könyvtár $TG43 rw,relatime,idmapped shared:1 - ext4 /dev/sda2 rw" > "$T/mi43"; : > "$T/log43"
( . "$T/h43.sh"; android_hide_ssh "$TG43" "$L43" ); rc=$?
check "[ $rc -eq 0 ] && grep -q ' $TG43/SSH ro,.* - tmpfs pi5-touch-home-ssh-hidden ' '$T/mi43'" "SSH elrejtve: tmpfs a csatolt Könyvtár/SSH-n"
check "grep -q 'mount -t tmpfs -o ro,nosuid,nodev,noexec,size=4k,mode=0555 pi5-touch-home-ssh-hidden' '$T/log43'" "üres, csak olvasható, noexec tmpfs"
check "! grep -q ' $TG43/Képek ' '$T/mi43' && ! grep -q ' $L43' '$T/mi43'" "a többi Könyvtár-mappa és a Linux oldali SSH érintetlen"
: > "$T/log43"
( . "$T/h43.sh"; android_hide_ssh "$TG43" "$L43" ); rc=$?
check "[ $rc -eq 0 ] && ! grep -q '^mount' '$T/log43' && [ \$(grep -c 'pi5-touch-home-ssh-hidden' '$T/mi43') -eq 1 ]" "ismételt hívás: nincs dupla csatolás"
echo "851 50 8:2 /home/u/Könyvtár $TG43 rw,relatime,idmapped shared:1 - ext4 /dev/sda2 rw" > "$T/mi43"; : > "$T/log43"
rmdir "$TG43/SSH"; ln -s "$T/elsewhere" "$TG43/SSH"
( . "$T/h43.sh"; android_hide_ssh "$TG43" "$L43" ) 2>/dev/null; rc=$?
check "[ $rc -ne 0 ] && ! grep -q '^mount' '$T/log43'" "Android oldalon symlinkre cserélt SSH: nincs csatolás"
( . "$T/h43.sh"; android_hide_ssh_or_unmount "$TG43" "$L43" ) 2>/dev/null; rc=$?
check "[ $rc -eq 2 ] && grep -q \"umount -l -- $TG43\$\" '$T/log43' && grep -q '^failed ' '$T/state43/android-library'" "nem rejthető → a Könyvtár leválasztva (biztonságos alapállapot)"
rm "$TG43/SSH"; mkdir "$TG43/SSH"
echo "851 50 8:2 /home/u/Könyvtár $TG43 rw,relatime,idmapped shared:1 - ext4 /dev/sda2 rw" > "$T/mi43"; : > "$T/log43"
mv "$L43/SSH" "$T/ssh-real"; ln -s "$T/elsewhere" "$L43/SSH"
( . "$T/h43.sh"; android_hide_ssh "$TG43" "$L43" ) 2>/dev/null; rc=$?
check "[ $rc -ne 0 ] && ! grep -q '^mount' '$T/log43'" "Linux oldali Könyvtár/SSH symlink: nincs csatolás"
rm "$L43/SSH"; mv "$T/ssh-real" "$L43/SSH"
touch "$T/mount-elsewhere"; : > "$T/log43"
( . "$T/h43.sh"; android_hide_ssh "$TG43" "$L43" ) 2>/dev/null; rc=$?
rm -f "$T/mount-elsewhere"
check "[ $rc -ne 0 ] && grep -q \"umount -l -- $T/elsewhere\$\" '$T/log43' && ! grep -q 'pi5-touch-home-ssh-hidden' '$T/mi43'" "verseny: máshová került tmpfs azonnal leválasztva"
check "grep -q 'android_hide_ssh_or_unmount \"\$target\" \"\$lib\"' '$ROOT' && [ \$(grep -c 'android_hide_ssh_or_unmount \"\$target\" \"\$lib\"' '$ROOT') -ge 3 ]" "rejtés minden csatolási ágon (idmap, bindfs, már csatolt)"
check "grep -B1 -A3 'android_umount_library() {' '$ROOT' >/dev/null && sed -n '/^android_umount_library() {/,/^}/p' '$ROOT' | grep -q 'umount -- \"\$target/SSH\"'" "leválasztáskor előbb az SSH rejtés"

echo "== 3.4 Csempe-injekciók: URL, ikon, név, betű, % az Exec sorban =="
python3 - "$S" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import settings as st
ok = lambda c, m: print(("  OK: " if c else "  HIBA: ") + m) or c
res = []
good = ["https://www.youtube.com", "http://homeassistant.local:8123", "https://példa.hu/a?b=1&c=%20#x"]
bad = ["javascript:alert(1)", "file:///etc/passwd", "https://x\nExec=evil", "https://a b", "https://x\"y",
       "https://x'y", "https://x\\y", "https://x<y", "ftp://x", "https://", "https:///etc", "", None, 5,
       "https://x" + "a" * 2100, "HTTP://x"]
res.append(ok(all(st.safe_url(u) for u in good), "safe_url: rendes http(s) URL-ek átmennek"))
res.append(ok(not any(st.safe_url(u) for u in bad), "safe_url: javascript:, file:, vezérlőkarakter, idézőjel, \\, <, ftp, üres elutasítva"))
cfg = st.defaults()
cfg["tiles"] = [
    {"id": "youtube", "name": "YouTube", "type": "webapp", "url": "https://www.youtube.com", "enabled": True},
    {"id": "home_assistant", "name": "Otthon", "type": "webapp", "url": "{home_assistant_url}", "enabled": True},
    {"id": "x1", "name": "Rossz\n[Desktop Entry]\nExec=evil", "type": "webapp",
     "url": "https://evil.example/a\nExec=/bin/sh", "enabled": True},
    {"id": "x2", "name": "Ikon\tteszt", "type": "webapp", "url": "https://ok.example/p%41",
     "icon_url": "file:///etc/shadow", "enabled": True},
    {"id": "x3", "name": "<b>", "type": "webapp", "url": "https://lt.example", "enabled": True},
    {"id": "x4", "name": "Ötös", "type": "webapp", "url": "https://otos.example", "enabled": True},
    {"id": "x5", "name": "3D nyomtató", "type": "webapp", "url": "https://3d.example", "enabled": True},
]
rows = {r[0]: r for r in st.webapp_entries(cfg)}
yt = rows.get("chrome-www.youtube.com__-Default")
res.append(ok(yt == ("chrome-www.youtube.com__-Default", "YouTube", "https://www.youtube.com",
                     "https://www.google.com/s2/favicons?domain=www.youtube.com&sz=128", "Y"),
              "meglévő YouTube csempe változatlan"))
ha = rows.get("chrome-homeassistant.local__-Default")
res.append(ok(ha is not None and ha[3] == "http://homeassistant.local:8123/static/icons/favicon-192x192.png" and ha[4] == "O",
              "meglévő Otthon (Home Assistant) csempe változatlan"))
res.append(ok(not any("evil" in r[2] for r in rows.values()), "vezérlőkarakteres URL-ű csempe kimaradt"))
x2 = rows.get("chrome-ok.example__p%41_-Default")
res.append(ok(x2 is not None and x2[1] == "Ikon teszt" and x2[3] == "", "érvénytelen ikon-cím eldobva, tab a névben szóköz"))
res.append(ok(rows["chrome-lt.example__-Default"][4] == "W", "nem betű kezdőkarakter (<) helyett W"))
res.append(ok(rows["chrome-otos.example__-Default"][4] == "Ö" and rows["chrome-3d.example__-Default"][4] == "3",
              "ékezetes betű és szám kezdőkarakter megmarad (Ö, 3)"))
res.append(ok(len(cfg["tiles"]) == 7 and st._merge(st.defaults(), cfg)["tiles"] == cfg["tiles"],
              "a kihagyott csempék a beállításokban megmaradnak"))
sys.exit(0 if all(res) else 1)
PY
# shellcheck disable=SC2181  # a heredocos python3 kilépési kódja: az if mögé nem fér el olvashatóan
[ $? -eq 0 ] && PASS=$((PASS + 9)) || FAIL=$((FAIL + 1))

extract_fn "$ROOT" tile_url_ok > "$T/tu.sh"
for u in "https://www.youtube.com" "http://homeassistant.local:8123" "https://a.hu/x?y=1&z=%41#q"; do
    check "( . '$T/tu.sh'; tile_url_ok '$u' )" "bash tile_url_ok: $u"
done
for u in 'file:///etc/passwd' 'javascript:x' 'https://a b' 'https://a"b' "https://a'b" 'https://a\b' 'https://a<b' 'https://' '-'; do
    printf '%s' "$u" > "$T/u.txt"
    check "! ( . '$T/tu.sh'; tile_url_ok \"\$(cat '$T/u.txt')\" )" "bash tile_url_ok elutasítja: $u"
done
check "! ( . '$T/tu.sh'; tile_url_ok \"\$(printf 'https://a\\tb')\" )" "bash tile_url_ok elutasítja: tab"

# Teljes tiles-sync a homokozóban: helyi HTTP szerver (PNG, file://-ra irányítás, túl nagy ikon)
TH="$T/tshome"; TA="$T/tsapp"
mkdir -p "$TH/.config/pi5-touch-home" "$TA"
cp "$S/settings.py" "$S/pth_fwcfg.py" "$TA/"
python3 - "$T/www" <<'PY'
import os, struct, sys, zlib
d = sys.argv[1]; os.makedirs(d, exist_ok=True)
def chunk(t, b): return struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b) & 0xffffffff)
png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)) + \
      chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00")) + chunk(b"IEND", b"")
open(os.path.join(d, "ok.png"), "wb").write(png)
open(os.path.join(d, "big.png"), "wb").write(png + b"\x00" * (3 * 1024 * 1024))
PY
python3 - "$T/www" "$T/port" 2>/dev/null <<'PY' &
import http.server, os, socketserver, sys
d, pf = sys.argv[1], sys.argv[2]
class H(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k): super().__init__(*a, directory=d, **k)
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path == "/redir.png":
            self.send_response(302); self.send_header("Location", "file:///etc/passwd"); self.end_headers(); return
        return super().do_GET()
srv = socketserver.TCPServer(("127.0.0.1", 0), H)
open(pf + ".tmp", "w").write(str(srv.server_address[1])); os.replace(pf + ".tmp", pf)
srv.timeout = 1
for _ in range(120):
    srv.handle_request()
PY
WWW_PID=$!
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -s "$T/port" ] && break; sleep 0.3; done
P="$(cat "$T/port" 2>/dev/null)"
python3 - "$TH/.config/pi5-touch-home/settings.json" "$P" <<'PY'
import json, sys
f, p = sys.argv[1], sys.argv[2]
tiles = [
    {"id": "t1", "name": "Jó", "type": "webapp", "url": "https://jo.example/a?q=%41", "icon_url": f"http://127.0.0.1:{p}/ok.png", "enabled": True},
    {"id": "t2", "name": "Átirányít", "type": "webapp", "url": "https://redir.example", "icon_url": f"http://127.0.0.1:{p}/redir.png", "enabled": True},
    {"id": "t3", "name": "Nagy", "type": "webapp", "url": "https://big.example", "icon_url": f"http://127.0.0.1:{p}/big.png", "enabled": True},
    {"id": "t4", "name": "Rossz", "type": "webapp", "url": "https://evil.example/\nExec=/bin/sh", "enabled": True},
]
json.dump({"setup_done": True, "tiles": tiles}, open(f, "w"))
PY
mkdir -p "$TH/.local/share/applications"
printf '[Desktop Entry]\nName=régi\nX-Pi5TouchHome-Tile=true\n' > "$TH/.local/share/applications/chrome-old.example__-Default.desktop"
printf '[Desktop Entry]\nName=sajat\n' > "$TH/.local/share/applications/sajat.desktop"
sed -e "s#^APP_DIR=.*#APP_DIR=$TA#" -e "s#^STATE=.*#STATE=$T/tsstate#" \
    -e "s#^SSH_HOME_OVERRIDE=.*#SSH_HOME_OVERRIDE=$TH#" "$ROOT" > "$T/rt"
UCUR="$(id -un)"
# shellcheck disable=SC2034  # a check() eval-lel olvassa
TS_OUT="$(SUDO_USER="$UCUR" bash "$T/rt" tiles-sync "$UCUR" 2>&1)"; rc=$?
kill "$WWW_PID" 2>/dev/null; wait "$WWW_PID" 2>/dev/null
AD="$TH/.local/share/applications"
check "[ $rc -eq 0 ]" "tiles-sync lefutott (rc=0)"
check "grep -qx 'Exec=/usr/bin/chromium \"--app=https://jo.example/a?q=%%41\"' '$AD/chrome-jo.example__a_-Default.desktop'" "Exec sorban idézőjel és a % duplázva"
check "[ -s '$TA/icons/chrome-jo.example__a_-Default.png' ]" "ikon letöltve (http, PNG)"
check "[ ! -e '$TA/icons/chrome-redir.example__-Default.png' ] && [ -s '$TA/icons/chrome-redir.example__-Default.svg' ]" "file://-ra irányítás elutasítva (betűs ikon)"
check "[ ! -e '$TA/icons/chrome-big.example__-Default.png' ]" "2 MB feletti ikon elutasítva"
check "[ -z \"\$(ls '$AD' | grep evil)\" ] && echo \"\$TS_OUT\" | grep -q 'kimaradt'" "érvénytelen URL-ű csempe kimaradt és jelezve"
check "grep -q 'kimaradt' '$TH/.cache/pi5-touch-home/errors.log'" "a kihagyás a felhasználó hibanaplójában"
check "[ ! -e '$AD/chrome-old.example__-Default.desktop' ] && [ -e '$AD/sajat.desktop' ]" "régi csempe .desktop törölve, a saját .desktop megmaradt"
check "grep -q '^SUDO_USER=\"\$U\" \"\$APP/pi5-touch-home-root\" tiles-sync' '$C' && ! grep -q 'settings.py\" webapps' '$C'" "config.sh a közös tiles-sync-et hívja"

echo "== 3.5 rc.xml: a csempe ablakmintája (match) nem törheti meg az XML-t =="
python3 - "$S" "$T/kb" <<'PY'
import json, os, subprocess, sys, xml.etree.ElementTree as ET
src, d = sys.argv[1], sys.argv[2]
os.makedirs(d, exist_ok=True)
sf = os.path.join(d, "s.json")
evil = '*x*" /><then><action name="Execute" command="touch /tmp/pwn" /></then><query identifier="*'
tiles = [
    {"id": "youtube", "name": "YouTube", "type": "webapp", "url": "https://www.youtube.com", "match": "*youtube*", "enabled": True},
    {"id": "e1", "name": "Rossz", "type": "webapp", "url": "https://a.example", "match": evil, "enabled": True},
    {"id": "b", "name": "Böngésző", "type": "browser", "url": "https://www.google.com", "match": "chromium*", "enabled": True},
]
json.dump({"tiles": tiles}, open(sf, "w"))
p = subprocess.run([sys.executable, os.path.join(src, "launcher.py"), "--keybinds"], capture_output=True, text=True,
                   env=dict(os.environ, PTH_SETTINGS=sf, PTH_TEST="1"))
kb = p.stdout
ok = True
def chk(c, m):
    global ok
    print(("  OK: " if c else "  HIBA: ") + m); ok = ok and c
try:
    root = ET.fromstring("<keyboard>" + kb + "</keyboard>")
    parsed = True
except ET.ParseError:
    parsed = False
chk(p.returncode == 0 and parsed, "a gyorsbillentyű XML érvényes rossz ablakmintával is")
chk("/tmp/pwn" not in kb, "a beinjektált Execute parancs nem került be")
chk('<query identifier="*youtube*" />' in kb and '<query identifier="chromium*" />' in kb,
    "a meglévő csempék ablakmintája változatlan")
qs = [q.get("identifier") for q in root.iter("query")] if parsed else []
chk(qs == ["*youtube*", "chromium*"], "a rossz minta helyett a W-2 csak indít (nincs query)")
chk("ablakmintája érvénytelen" in p.stderr, "a kihagyás jelezve (stderr)")
sys.exit(0 if ok else 1)
PY
# shellcheck disable=SC2181  # a heredocos python3 kilépési kódja: az if mögé nem fér el olvashatóan
[ $? -eq 0 ] && PASS=$((PASS + 5)) || FAIL=$((FAIL + 1))

echo "== 3.7 Egységes Android csomagnév-minta (root segéd, settings.py, android.py) =="
GOOD_PKGS="com.xiaomi.smarthome com.google.android.youtube org.lineageos.jelly a.b com.x1.y_2 com.foo.3d"
BAD_PKGS="-x.y waydroid com. .com.x com..x 1com.x com.x- com.x-y com;id.x com.x/y"
grep -E '^(PKG_RE=|valid_pkg\(\) \{)' "$ROOT" > "$T/vp.sh"
for p in $GOOD_PKGS; do check "( . '$T/vp.sh'; valid_pkg '$p' )" "bash valid_pkg elfogadja: $p"; done
for p in $BAD_PKGS; do check "! ( . '$T/vp.sh'; valid_pkg '$p' )" "bash valid_pkg elutasítja: $p"; done
check "! ( . '$T/vp.sh'; valid_pkg \"com.\$(printf 'a%.0s' \$(seq 1 260))\" )" "bash valid_pkg elutasítja: 255 karakternél hosszabb"
python3 - "$S" "$GOOD_PKGS" "$BAD_PKGS" <<'PY'
import os, sys
os.environ["PTH_TEST"] = "1"
sys.path.insert(0, sys.argv[1])
import settings as st, android as an
good, bad = sys.argv[2].split(), sys.argv[3].split()
r = all(st.valid_package(p) and an.valid_package(p) for p in good) and \
    not any(st.valid_package(p) or an.valid_package(p) for p in bad)
print(("  OK" if r else "  HIBA") + ": settings.py és android.py ugyanazt fogadja el, mint a root segéd")
r2 = an._valid_pkg("Waydroid") and not an.valid_package("Waydroid")
print(("  OK" if r2 else "  HIBA") + ": a „Waydroid” álnév csak ablakműveletnél érvényes")
ok3, msg = an.launch_app("-x.y")
r3 = (not ok3) and "Érvénytelen" in msg
print(("  OK" if r3 else "  HIBA") + ": launch_app kötőjellel kezdődő csomagnevet nem indít")
m = st._merge(st.defaults(), {"android": {"app_modes": {"com.xiaomi.smarthome": "portrait", "-x.y": "portrait"},
                                          "keep_enabled_apps": ["com.android.gallery3d", "bad-pkg"]}})
r4 = m["android"]["app_modes"] == {"com.xiaomi.smarthome": "portrait"} and \
     m["android"]["keep_enabled_apps"] == ["com.android.gallery3d"]
print(("  OK" if r4 else "  HIBA") + ": settings.json: valódi csomagnevek megmaradnak, a hibásak nem jutnak tovább")
sys.exit(0 if (r and r2 and r3 and r4) else 1)
PY
# shellcheck disable=SC2181  # a heredocos python3 kilépési kódja: az if mögé nem fér el olvashatóan
[ $? -eq 0 ] && PASS=$((PASS + 4)) || FAIL=$((FAIL + 1))
sed -e "s#^STATE=.*#STATE=$T/pkstate#" -e "s#^WAYDROID_LOCK=.*#WAYDROID_LOCK=$T/wd.lock#" \
    -e "s#^WAYDROID_LXC_DIR=.*#WAYDROID_LXC_DIR=$T/nolxc#" "$ROOT" > "$T/rtp"
for a in "android-window launch -x.y landscape 1280 607" "android-window close --help" \
         "android-app-enable -x.y" "android-app-disable com.x;id" "android-window launch Waydroid landscape 1280 607"; do
    # shellcheck disable=SC2086
    bash "$T/rtp" $a >/dev/null 2>&1; rc=$?
    check "[ $rc -eq 64 ]" "root segéd elutasítja (64): $a"
done
bash "$T/rtp" android-window apply Waydroid landscape 1280 607 >/dev/null 2>&1; rc=$?
check "[ $rc -ne 64 ]" "root segéd: android-window apply Waydroid továbbra is érvényes"

echo "== 3.8 sudoers és root környezet: nincs nyers vcgencmd, fix lekérdezések, tiszta env =="
check "grep -q 'NOPASSWD: \$APP/pi5-touch-home-root\" >' '$C' && ! grep -q 'NOPASSWD: /usr/bin/vcgencmd' '$C'" "sudoers: csak a root segéd (nyers vcgencmd nélkül)"
check "! grep -rn \"sudo -n vcgencmd\\|sudo -n /usr/bin/vcgencmd\" '$S'/*.py '$S/pi5-touch-home-measure' | grep -q ." "sehol nincs nyers 'sudo -n vcgencmd' hívás"
check "grep -q 'VCG_ROOT = f\"sudo -n {ROOT_HELPER} vcgencmd\"' '$S/launcher.py' && grep -q \"V='{VCG_ROOT}'\" '$S/launcher.py' && grep -q \"V='{self.m.VCG_ROOT}'\" '$S/settings_dev.py'" "launcher / Fejlesztői kategória: a root segéd vcgencmd alparancsa a tartalék"
cat > "$T/vc" <<'EOF'
#!/bin/bash
echo "ARGS=$*"
echo "ENV=$(env | grep -cE '^(PTH_|PYTHON|GIT_|LD_)')"
EOF
chmod +x "$T/vc"
sed -e "s#^VC=.*#VC=$T/vc#" "$ROOT" > "$T/rtv"
for q in "get_throttled" "pmic_read_adc EXT5V_V" "pmic_read_adc VDD_CORE_V" "measure_clock arm" "measure_clock v3d" \
         "get_config arm_freq" "get_config v3d_freq" "measure_temp"; do
    # shellcheck disable=SC2086
    O="$(bash "$T/rtv" vcgencmd $q 2>&1)"; rc=$?
    check "[ $rc -eq 0 ] && echo \"\$O\" | grep -qx 'ARGS=$q'" "vcgencmd $q: átmegy, változatlan paraméterekkel"
done
for q in "set_logging level=0" "vcos log" "get_config int" "otp_dump" "" "get_throttled;id" "measure_clock arm extra"; do
    # shellcheck disable=SC2086
    bash "$T/rtv" vcgencmd $q >/dev/null 2>&1; rc=$?
    check "[ $rc -eq 64 ]" "vcgencmd '$q': elutasítva (64)"
done
# shellcheck disable=SC2034  # a check() eval-lel olvassa
O="$(env PTH_X=1 PYTHONPATH=/tmp/evil PYTHONSTARTUP=/tmp/x GIT_DIR=/tmp/g LD_PRELOAD= bash "$T/rtv" vcgencmd get_throttled 2>&1)"
check "echo \"\$O\" | grep -qx 'ENV=0'" "PTH_* / PYTHON* / GIT_* / LD_* változók törölve"
check "head -n 80 '$ROOT' | grep -q '^umask 022' && head -n 80 '$ROOT' | grep -q 'PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'" "umask 022 és fix PATH (rootként)"

echo "== 7.2 android-mount: hibás mount → nincs csendes visszaesés sima bindre =="
{
    extract_fn "$ROOT" home_path; echo "MOUNTINFO=$T/mi72"; echo "STATE=$T/state72"
    extract_fn "$ROOT" mounted_at; extract_fn "$ROOT" atomic_put; extract_fn "$ROOT" android_library_status
    extract_fn "$ROOT" library_mount_verify; extract_fn "$ROOT" android_mount_library
    cat <<EOF
user_mkdir() { shift; mkdir -p -- "\$@"; }
chown() { :; }
findmnt() { :; }
# hamis mount / bindfs: minden kísérlet naplózva; a „mount_ok” jelzőnél sikerül
mount() { echo "mount \$*" >> "$T/log72"; [ -f "$T/mount_ok" ] || return 32
    echo "910 50 8:2 /home/u/Könyvtár \${@: -1} rw,relatime,idmapped shared:1 - ext4 /dev/sda2 rw" >> "$T/mi72"; }
bindfs() { echo "bindfs \$*" >> "$T/log72"; return 1; }
umount() { echo "umount \$*" >> "$T/log72"; }
android_hide_ssh_or_unmount() { echo "hide \$*" >> "$T/log72"; return 0; }
EOF
} > "$T/h72.sh"
H72="$T/h72"; mkdir -p "$H72/Könyvtár" "$H72/.local/share/waydroid/data/media/0" "$T/state72"
H72="$(realpath "$H72")"; : > "$T/mi72"; : > "$T/log72"
OUT="$(. "$T/h72.sh"; android_mount_library "$(id -un)" "$H72" 2>&1)"; rc=$?
check "[ $rc -eq 2 ]" "mount és bindfs hiba: rc=2"
check "grep -q 'X-mount.idmap=' '$T/log72' && grep -q '^bindfs ' '$T/log72'" "előbb idmap, aztán bindfs próbálkozás"
check "[ \"\$(grep -c '^mount ' '$T/log72')\" = 1 ] && ! grep -q '^mount --bind -- ' '$T/log72'" "nincs sima (UID-leképezés nélküli) mount --bind visszaesés"
check "[ ! -s '$T/mi72' ] && ! grep -q '^hide ' '$T/log72'" "semmi nincs csatolva"
check "grep -q '^failed ' '$T/state72/android-library'" "a felület állapota: failed"
check "echo \"\$OUT\" | grep -q 'nem sikerült'" "magyar hibaüzenet"
: > "$T/mount_ok"; : > "$T/log72"
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT="$(. "$T/h72.sh"; android_mount_library "$(id -un)" "$H72" 2>&1)"; rc=$?
check "[ $rc -eq 0 ] && grep -q '^ok ' '$T/state72/android-library' && grep -q '^hide ' '$T/log72'" "kontroll: sikeres idmap csatolásnál ok + SSH rejtés"

echo "== 3.9 Időzóna: betűvel kezdődő minta, szó szerinti egyezés, '--' =="
mkdir -p "$T/tzbin"
cat > "$T/tzbin/timedatectl" <<'TZEOF'
#!/bin/bash
case "$1" in
    list-timezones) printf '%s\n' Europe/Budapest UTC America/Argentina/Buenos_Aires Etc/GMT+1 ;;
    set-timezone) echo "SET $*" >> "$TZLOG" ;;
esac
TZEOF
chmod +x "$T/tzbin/timedatectl"
tzrun() { env PATH="$T/tzbin:$PATH" TZLOG="$T/tz.log" bash "$ROOT" timezone "$@" >/dev/null 2>&1; }
: > "$T/tz.log"
for z in Europe/Budapest UTC Etc/GMT+1; do
    tzrun "$z"; rc=$?
    check "[ $rc -eq 0 ] && tail -1 '$T/tz.log' | grep -qx 'SET set-timezone -- $z'" "érvényes zóna ($z): beállítva, '--' után"
done
: > "$T/tz.log"
for z in "-x" "--help" "../etc/passwd" "Europe/../UTC" "1abc" "Europe/Budapest;id" "Europe/Budapes" "Europe" ".UTC" ""; do
    tzrun "$z"; rc=$?
    check "[ $rc -eq 64 ]" "rossz zóna '$z': elutasítva (64)"
done
tzrun Europe/Budapest extra; rc=$?
check "[ $rc -eq 64 ]" "plusz paraméter: elutasítva (64)"
tzrun; rc=$?
check "[ $rc -eq 64 ]" "paraméter nélkül: elutasítva (64)"
check "[ ! -s '$T/tz.log' ]" "elutasításkor a timedatectl set-timezone nem futott"
check "grep -q 'timedatectl set-timezone -- \"\$TZ_VAL\"' '$C'" "config.sh: set-timezone '--' után"
check "grep -Fq '[A-Za-z][A-Za-z0-9_./+-]{0,63}' '$S/settings.py'" "settings.py: betűvel kezdődő időzóna-minta"

echo
echo "Eredmény: $PASS OK, $FAIL HIBA"
[ "$FAIL" -eq 0 ]
