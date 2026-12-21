#!/bin/bash
# Telepítés / eltávolítás / ellenőrzés (2. kör) homokozós próbája – root NÉLKÜL, a valódi
# rendszer érintése nélkül. A valódi uninstallt NEM futtatja.
#   bash tests/test-install.sh
set -u
D="$(cd "$(dirname "$0")" && pwd)"
if [ -f "$D/src/pi5-touch-home-uninstall" ]; then S="$D/src"; R="$D"; else S="$D/../src"; R="$D/.."; fi
T="${TMPDIR:-/tmp}/pth-install-test.$$"
rm -rf "$T"; mkdir -p "$T"
trap 'rm -rf "$T"' EXIT
FAIL=0
check() { if eval "$1"; then echo "   ✓ $2"; else echo "   ✗ $2"; FAIL=1; fi; }
# a szkriptből egy függvény (név() { … } a következő, oszlop 0-s "}"-ig) kivágása
extract_fn() { sed -n "/^$2() {/,/^}/p" "$1"; }

echo "== 1. Szintaxis"
for f in "$R/setup.sh" "$R/config.sh" "$R/android.sh" "$S/pi5-touch-home-uninstall" "$S/pi5-touch-home-check" "$S/pi5-touch-home-root"; do
    [ -f "$f" ] || continue
    check "bash -n '$f'" "bash -n $(basename "$f")"
done
check "python3 -m py_compile '$S/pth_fwcfg.py'" "py_compile pth_fwcfg.py"

echo "== 2. uninstall: ~/Könyvtár és csatolások (2.1)"
U="$S/pi5-touch-home-uninstall"
check "grep -q -- '--delete-library) DEL_LIB=1' '$U'" "van --delete-library kapcsoló"
check "! grep -nE 'rm -rf[^#]*\"\\\$LIB_DIR\"' '$U' | grep -v 'one-file-system \"\\\$LIB_DIR\"' | grep -q ." "a Könyvtárat csak egyetlen (kapcsolós) rm törli"
# shellcheck disable=SC2016  # szándékosan szó szerinti: a mintában a $ betű szerint értendő
LIBRM="$(grep -n 'rm -rf --one-file-system "$LIB_DIR"' "$U" | cut -d: -f1)"
# shellcheck disable=SC2016  # szándékosan szó szerinti: a mintában a $ betű szerint értendő
DELIF="$(grep -n 'if \[ "$DEL_LIB" = 1 \]; then' "$U" | tail -n1 | cut -d: -f1)"
check "[ -n '$LIBRM' ] && [ -n '$DELIF' ] && [ '$DELIF' -lt '$LIBRM' ] && [ \$(( LIBRM - DELIF )) -le 3 ]" "a Könyvtár törlése a DEL_LIB feltétel alatt van"
FIRST_RM="$(grep -nE '^[[:space:]]*rm -(r|f|rf) |^[[:space:]]*rm -f /etc' "$U" | head -n1 | cut -d: -f1)"
MNT_CHK="$(grep -n 'Nem sikerült leválasztani' "$U" | cut -d: -f1)"
# shellcheck disable=SC2016  # szándékosan szó szerinti: a mintában a $ betű szerint értendő
ABORT="$(grep -nF '"$APP/pi5-touch-home-root" clock abort' "$U" | head -n1 | cut -d: -f1)"
check "[ -n '$MNT_CHK' ] && [ '$MNT_CHK' -lt '$FIRST_RM' ]" "a csatolás-ellenőrzés (exit 1) minden rm előtt van (sor $MNT_CHK < $FIRST_RM)"
check "[ -n '$ABORT' ] && [ '$ABORT' -lt '$FIRST_RM' ]" "aktív próbánál clock abort a törlések előtt"
# mounts_under: oktális escape (\040 = szóköz) és UTF-8 (Könyvtár) visszafejtés, mélyebb előre
extract_fn "$U" mounts_under > "$T/mu.sh"
H="/home/pr ba"
cat > "$T/mountinfo" <<EOF
22 1 259:2 / / rw,relatime shared:1 - ext4 /dev/sda2 rw
90 22 259:2 /home/pr\\040ba/K\\303\\266nyvt\\303\\241r /home/pr\\040ba/.local/share/waydroid/data/media/0/K\\303\\266nyvt\\303\\241r rw,idmapped shared:1 - ext4 /dev/sda2 rw
91 22 0:50 / /home/pr\\040ba/.local/share/waydroid/data/media/0/K\\303\\266nyvt\\303\\241r/Zene rw - tmpfs tmpfs rw
92 22 0:51 / /home/pr\\040ba/.local/share/waydroid_other rw - tmpfs tmpfs rw
EOF
OUT="$(. "$T/mu.sh"; PTH_MOUNTINFO="$T/mountinfo" mounts_under "$H/.local/share/waydroid")"
check "[ \"\$(printf '%s\n' \"\$OUT\" | wc -l)\" = 2 ]" "két csatolás a Waydroid adatkönyvtár alatt (a waydroid_other nem)"
check "[ \"\$(printf '%s\n' \"\$OUT\" | head -n1)\" = '$H/.local/share/waydroid/data/media/0/Könyvtár/Zene' ]" "visszafejtett útvonal, a mélyebb csatolás elöl"
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT="$(. "$T/mu.sh"; PTH_MOUNTINFO="$T/mountinfo" mounts_under "/home/nincs")"
check "[ -z \"\$OUT\" ]" "idegen útvonal alatt nincs találat"

echo "== 3. uninstall: visszaállítás csak a listából (2.2)"
check "grep -q 'CHANGES_LIST=\"\$STATE/disabled-units\"' '$U'" "a lista: /var/lib/pi5-touch-home/disabled-units"
check "grep -q '^# legacy' '$R/config.sh' || grep -q '# legacy' '$R/config.sh'" "config.sh régi telepítésnél legacy jelölőt ír"
check "grep -q 'Figyelem: nincs pontos lista' '$U'" "lista nélkül (régi telepítés) figyelmeztet, és a régi viselkedés marad"
check "grep -q 'record_change \"disable \$u\"' '$R/config.sh'" "config.sh feljegyzi a ténylegesen kikapcsolt unitot"
check "grep -q 'record_change \"mask \$t\"' '$R/setup.sh'" "setup.sh feljegyzi a maszkolt sleep targeteket"
check "grep -qF '# pi5-touch-home-[a-z]*' '$U'" "tűzfalszabályok törlése a root segéd nélkül is (minden pi5-touch-home-* szabály)"
check "grep -q 'pkill -u \"\$U\" -f \"\$APP/speaker.py\"' '$U' && grep -q 'pkill -u \"\$U\" -x wayvnc' '$U' && grep -q 'pkill -u \"\$U\" -f \"\$APP/launcher.py\"' '$U'" "futó speaker / wayvnc / launcher leállítása"
check "grep -q 'dconf-profile' '$U'" "dconf profil: jelölő-alapú visszaállítás"
# a listafeldolgozó ciklus kipróbálása álsystemctl-lel
mkdir -p "$T/bin"
cat > "$T/bin/systemctl" <<EOF
#!/bin/sh
echo "\$*" >> "$T/systemctl.log"
exit 0
EOF
chmod +x "$T/bin/systemctl"
printf '%s\n' '# Pi5 Touch Home: …' 'disable cups.service' 'mask sleep.target' 'disable rossz;név' 'disable e2scrub_reap.service' > "$T/list"
# shellcheck disable=SC2016  # szándékosan szó szerinti: a mintában a $ betű szerint értendő
LOOP="$(sed -n '/^if \[ -f "\$CHANGES_LIST" \]; then$/,/^fi$/p' "$U" | sed -n '/while read -r act unit/,/done < "\$CHANGES_LIST"/p')"
# shellcheck disable=SC2034  # a check() eval-lel olvassa
( PATH="$T/bin:$PATH"; CHANGES_LIST="$T/list"; eval "$LOOP" ) >/dev/null 2>&1
check "grep -qx 'enable cups.service' '$T/systemctl.log' && grep -qx 'enable e2scrub_reap.service' '$T/systemctl.log' && grep -qx 'unmask sleep.target' '$T/systemctl.log'" "a listában szereplők visszakapcsolva"
check "! grep -q 'rossz' '$T/systemctl.log' && ! grep -q 'ModemManager' '$T/systemctl.log'" "érvénytelen név kihagyva, más unit nem érintett"

echo "== 4. config.txt írók: csak a közös logikán át (2.3, 2.4)"
check "! grep -nE \"sed -i[^|]*(config\\.txt|\\\$CFG|\\\$FW|\\\$CMDLINE|cmdline\\.txt)\" '$R/setup.sh' '$S/pi5-touch-home-root' | grep -q ." "nincs helyben (sed -i) írt config.txt / cmdline.txt"
check "! grep -nE '>>? *\"?\\\$(CFG|FW|CMDLINE)\"?( |$)' '$R/setup.sh' '$S/pi5-touch-home-root' | grep -q ." "nincs közvetlen >> / > átirányítás a config.txt-be"
check "grep -q '\"\$FWCFG\" ensure-usb \"\$CFG\"' '$R/setup.sh' &&grep -q 'ensure-usb \"\$FW\"' '$S/pi5-touch-home-root'" "setup.sh és root psu: ensure-usb"
check "grep -q 'cmdline-add \"\$CMDLINE\" \"\$tok\"' '$R/setup.sh' && grep -q 'psi=1 consoleblank=0 cgroup_enable=memory cgroup_memory=1' '$R/setup.sh'" "setup.sh: cmdline.txt a közös logikával (psi=1, consoleblank=0, cgroup memory)"
check "grep -q 'kernel=kernel8.img' '$R/setup.sh'" "setup.sh: kernel=kernel8.img a közös logikával"
check "grep -q 'usb-status' '$R/config.sh' && grep -q 'usb-status' '$S/pi5-touch-home-check'" "config.sh és check: szekciótudatos usb-status"
check "grep -q 'import pth_fwcfg' '$S/settings.py'" "settings.py: közös logika"
check "grep -q 'flock -w 10 8' '$S/pi5-touch-home-root'" "kv_set zár alatt"

echo "== 5. setup.sh (Pi OS Lite trixie)"
check "! grep -vE '^[[:space:]]*#' '$R/setup.sh' | grep -qE 'curl[^#]*\\| *(sudo )?bash'" "nincs curl | bash"
GREETD="$(grep -n '^systemctl enable --force greetd' "$R/setup.sh" | cut -d: -f1)"
# shellcheck disable=SC2016  # szándékosan szó szerinti: a mintában a $ betű szerint értendő
OTHER_DM="$(grep -nF 'systemctl disable "${other_dm}"' "$R/setup.sh" | cut -d: -f1)"
check "[ -n '$GREETD' ] && [ -n '$OTHER_DM' ] && [ '$GREETD' -lt '$OTHER_DM' ]" "más display manager csak a greetd engedélyezése után kapcsol ki"
check "grep -q 'id.waydro.Container.service' '$R/setup.sh'" "waydroid-container: ugyanaz a D-Bus feltétel, mint a config.sh-ban"
check "! grep -hvE '^[[:space:]]*#' '$R/setup.sh' '$R/config.sh' | grep -E 'apt-get ' | grep -vqE 'Lock::Timeout|APT_LOCK_WAIT'" "minden apt-get vár a dpkg zárra"
check "grep -q 'cloud-init status --wait' '$R/setup.sh'" "cloud-init megvárása"
check "! grep -q 'snap install' '$R/setup.sh' && grep -q '^chromium' '$R/packages.txt'" "Chromium deb csomagból, nincs snap install"
check "grep -q 'repo.waydro.id' '$R/setup.sh' && grep -q 'Suites: trixie' '$R/setup.sh'" "Waydroid tároló trixie-re (deb822)"
check "grep -q 'retry_net' '$R/setup.sh' && grep -q 'retry_net' '$R/config.sh'" "3× hálózati újrapróbálás (setup.sh + config.sh)"
check "! grep -q 'rpi-eeprom' '$R/setup.sh' && ! grep -q 'rpi-eeprom' '$R/config.sh'" "EEPROM-hoz nem nyúl a telepítő"
DMG="$(grep -n 'pi5-touch-home-root dm-guard setup' "$R/setup.sh" | cut -d: -f1)"
check "[ -n '$DMG' ] && [ '$GREETD' -lt '$DMG' ] && [ '$DMG' -lt '$OTHER_DM' ]" "setup.sh: dm-guard ellenőrzés a greetd után, más DM kikapcsolása előtt"
check "grep -q 'DM_OK\" = 1 ] && grep' '$R/setup.sh'" "más DM csak sikeres dm-guard után kapcsol ki"
check "grep -q 'xdg-desktop-portal-gnome-' '$R/setup.sh' && grep -q 'xdg-desktop-portal-gnome-' '$R/config.sh'" "setup.sh és config.sh: nautilus portal-gnome nélkül"
check "! grep -qE '^(ubuntu-desktop-minimal|language-pack-|wsdd-server|wsdd$)' '$R/packages.txt'" "packages.txt: nincsenek Ubuntu-saját csomagok"
check "grep -q '^locales' '$R/packages.txt' && grep -q '^wsdd2' '$R/packages.txt'" "packages.txt: locales és wsdd2 szerepel"

echo "== 6. check (2.6)"
C="$S/pi5-touch-home-check"
check "grep -q 'grep -qxF -- \"\$p\"' '$C'" "csomagnév: grep -qxF --"
check "grep -q 'SUDO_USER=\"\$U\" exec bash' '$C'" "javításnál SUDO_USER=\"\$U\""
check "grep -q 'ehhez sudo kell' '$C'" "nem-root: a kihagyott ufw / sshd -t nem [OK]"
extract_fn "$C" cfg_sh_trusted > "$T/tr.sh"
printf 'echo x\n' > "$T/config.sh"
check "! ( . '$T/tr.sh'; cfg_sh_trusted '$T/config.sh' )" "nem root tulajdonú config.sh nem futhat automatikusan"
if [ -f /etc/hostname ] && [ "$(stat -c %u /etc 2>/dev/null)" = 0 ]; then
    check "( . '$T/tr.sh'; cfg_sh_trusted /etc/hostname )" "root tulajdonú, mások által nem írható fájl elfogadva (/etc/hostname)"
fi
# --no-fix futás homokozó config.txt-vel (nem-root, nem módosít semmit)
printf '[all]\nusb_max_current_enable=1\n' > "$T/c1.txt"
printf '[all]\na=1\n[pi4]\nusb_max_current_enable=1\n' > "$T/c2.txt"
printf '{"power_supply": "non_official"}\n' > "$T/s.json"
# shellcheck disable=SC2034  # a check() eval-lel olvassa
O1="$(PTH_FW_CONFIG="$T/c1.txt" PTH_SETTINGS="$T/s.json" bash "$C" --no-fix 2>&1)"
# shellcheck disable=SC2034  # a check() eval-lel olvassa
O2="$(PTH_FW_CONFIG="$T/c2.txt" PTH_SETTINGS="$T/s.json" bash "$C" --no-fix 2>&1)"
check "grep -q 'usb_max_current_enable=1 jelen van és érvényes' <<< \"\$O1\"" "check: [all] alatti sor → [OK]"
check "grep -q 'NEM ÉRVÉNYES Pi 5-ön' <<< \"\$O2\"" "check: csak [pi4] alatti sor → [HIBA]"
if [ "$(id -u)" != 0 ]; then
    check "! grep -q '\\[OK\\].*SSH drop-in jelen van' <<< \"\$O1\"" "check nem-rootként nem ír [OK]-t az sshd -t nélkül"
fi

echo "== 7. config.sh (2.7)"
CS="$R/config.sh"
check "! grep -q '/tmp/pth-keybinds' '$CS'" "nincs fix /tmp/pth-keybinds.xml"
check "! grep -E '^cat > \"\\\$APP/' '$CS' | grep -vq '\\.new\"'" "a \$APP alatti fájlok .new + mv lépéssel íródnak"
check "grep -q 'ET.fromstring(s)' '$CS' && grep -q 'rc.xml.new\" \"\$APP/labwc/rc.xml\"' '$CS'" "rc.xml: XML-ellenőrzés + atomi csere"
check "grep -A6 'if visudo -cf' '$CS' | grep -q 'exit 1'" "visudo hiba → kilépés hibakóddal"
check "grep -q 'YouTube VP9 kiegészítő csomagolása nem sikerült' '$CS'" "pack-crx.py hiba → figyelmeztetés"
check "! grep -q 'disk-cache-dir=/tmp' '$CS' && ! grep -q 'chromium-cache\",' '$S/launcher.py' && ! grep -q '/tmp/chromium-cache' '$S/launcher.py'" "Chromium cache nem a /tmp alatt"
# rc.xml generálás: a beágyazott Python sablonnal, érvénytelen gyorsbillentyűnél a régi marad
PYRC="$(sed -n "/^python3 - \"\$APP\/labwc\/rc.xml.tpl\"/,/^EOF\$/p" "$CS" | sed '1d;$d')"
printf '<labwc_config>\n<!--APP-KEYBINDS-->\n</labwc_config>\n' > "$T/rc.tpl"
python3 -c "$PYRC" "$T/rc.tpl" "$T/rc.ok" '<keybind key="W-1"/>' 2>/dev/null
check "grep -q 'W-1' '$T/rc.ok'" "rc.xml: gyorsbillentyű beillesztve"
python3 -c "$PYRC" "$T/rc.tpl" "$T/rc.bad" '<keybind key="W-1">' 2>/dev/null; rc=$?
check "[ '$rc' != 0 ] && [ ! -s '$T/rc.bad' ]" "rc.xml: érvénytelen XML → hiba, nincs kimenet"

echo "== 8. android.sh (2.8)"
A="$R/android.sh"
check "! grep -q 'unzip' '$A' || ! grep -qE '^[^#]*\\bunzip -o' '$A'" "nincs unzip függőség"
check "grep -q 'command -v waydroid' '$A'" "waydroid meglétének ellenőrzése"
PYZ="$(sed -n "/^python3 - \"\$IMG\"/,/^EOF\$/p" "$A" | sed '1d;$d')"
python3 - "$T" <<'EOF'
import os, sys, zipfile
t = sys.argv[1]
with zipfile.ZipFile(os.path.join(t, "s.zip"), "w") as z:
    z.writestr("system.img", b"S" * 1000)
    z.writestr("../../evil.sh", b"rossz")
    z.writestr("README", b"x")
with zipfile.ZipFile(os.path.join(t, "v.zip"), "w") as z:
    z.writestr("sub/vendor.img", b"V" * 500)
with zipfile.ZipFile(os.path.join(t, "bad.zip"), "w") as z:
    z.writestr("other.img", b"x")
EOF
mkdir -p "$T/img"
python3 -c "$PYZ" "$T/img" "$T/s.zip" system.img "$T/v.zip" vendor.img >/dev/null 2>&1; rc=$?
check "[ '$rc' = 0 ] && [ \"\$(stat -c %s '$T/img/system.img')\" = 1000 ] && [ \"\$(stat -c %s '$T/img/vendor.img')\" = 500 ]" "system.img + vendor.img kibontva"
check "[ \"\$(ls -A '$T/img' | wc -l)\" = 2 ] && [ ! -e '$T/evil.sh' ] && [ ! -e '$T/img/README' ]" "más fájl (README, ../evil.sh) nem került ki"
python3 -c "$PYZ" "$T/img" "$T/s.zip" system.img "$T/bad.zip" vendor.img >/dev/null 2>&1; rc=$?
check "[ '$rc' != 0 ] && [ \"\$(stat -c %s '$T/img/vendor.img')\" = 500 ]" "hiányzó vendor.img → hiba, a meglévő érintetlen"

echo "== 7.2 Verzió: git HEAD / .build-version (config.sh)"
# A config.sh verzió-részlete (python3 - "$SRC" "$APP/VERSION" <<'EOF' … EOF) külön fájlba
python3 - "$R/config.sh" "$T/ver.py" <<'PY'
import re, sys
s = open(sys.argv[1], encoding="utf-8").read()
m = re.search(r'python3 - "\$SRC" "\$APP/VERSION"(?: "\$STATE/app-installed")? <<\'EOF\'\n(.*?)\nEOF\n', s, re.S)
open(sys.argv[2], "w", encoding="utf-8").write(m.group(1) + "\n")
PY
G="$T/vsrc"; mkdir -p "$G/src"
echo "v9.8.7" > "$G/VERSION"; echo "echo config" > "$G/config.sh"; echo "print(1)" > "$G/src/a.py"
git -C "$G" init -q && git -C "$G" -c user.email=t@example.com -c user.name=T add -A &&
    git -C "$G" -c user.email=t@example.com -c user.name=T commit -q -m v
HEAD7="$(git -C "$G" rev-parse --short=7 HEAD)"
ver() { python3 "$T/ver.py" "$1" "$T/VERSION.out" >/dev/null 2>&1 && cat "$T/VERSION.out"; }
printf 'commit deadbee\ndate 2020-01-01\n' > "$G/.build-version"
V="$(ver "$G")"
check "echo '$V' | grep -q '^v9.8.7 $HEAD7 ' && ! echo '$V' | grep -q 'deadbee\|modified'" "git munkakönyvtár: a valódi HEAD az elsődleges, az elavult .build-version nem ($V)"
echo "# helyi" >> "$G/config.sh"
V="$(ver "$G")"
# shellcheck disable=SC1111  # magyar „…” idézőjel a kiírt szövegben, szándékos
check "echo '$V' | grep -q ' modified\$'" "piszkos git fa (módosított config.sh): „modified” jelzés"
git -C "$G" checkout -q -- config.sh
( cd "$G" && bash "$R/scripts/version.sh" )
check "grep -q '^commit $HEAD7\$' '$G/.build-version' && grep -q '^file [0-9a-f]* config.sh\$' '$G/.build-version'" "scripts/version.sh: .build-version a HEAD-ből"
E="$T/vexp"; mkdir -p "$E"; git -C "$G" archive HEAD | tar -x -C "$E"; cp "$G/.build-version" "$E/"
V="$(ver "$E")"
check "echo '$V' | grep -q '^v9.8.7 $HEAD7 ' && ! echo '$V' | grep -q modified" "git nélküli másolat: a .build-version commitja, változatlan fájlok"
echo "# helyi" >> "$E/src/a.py"
V="$(ver "$E")"
# shellcheck disable=SC1111  # magyar „…” idézőjel a kiírt szövegben, szándékos
check "echo '$V' | grep -q ' modified\$'" "git nélkül, eltérő fájl: „modified” jelzés"
rm -f "$E/.build-version"
V="$(ver "$E")"
check "[ '$V' = 'v9.8.7' ]" "se git, se .build-version: csak a kiadási verzió ($V)"
rm -rf "$G/.git"; printf 'commit\n' > "$G/.build-version"
V="$(ver "$G")"
check "[ '$V' = 'v9.8.7' ]" "csonka .build-version: nem száll el, csak a kiadási verzió"

echo
[ "$FAIL" = 0 ] && echo "MINDEN RENDBEN" || echo "VOLT HIBA"
exit "$FAIL"
