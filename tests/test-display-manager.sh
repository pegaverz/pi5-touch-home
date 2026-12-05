#!/bin/bash
# Display manager védelem (greetd) homokozós próbája – root NÉLKÜL, a valódi /etc, systemd és
# debconf érintése nélkül. Szimulálja, hogy egy gdm3-frissítés postinst-je visszaveszi a
# display-managert (symlink + /etc/X11/default-display-manager), majd a dpkg utóhook
# (DPkg::Post-Invoke) és külön a pi5-touch-home-check javító módja helyreállítja.
#   bash tests/test-display-manager.sh
set -u
D="$(cd "$(dirname "$0")" && pwd)"
if [ -f "$D/src/pi5-touch-home-root" ]; then S="$D/src"; R="$D"; else S="$D/../src"; R="$D/.."; fi
T="${TMPDIR:-/tmp}/pth-dm-test.$$"
rm -rf "$T"; mkdir -p "$T/etc/systemd/system" "$T/etc/X11" "$T/etc/greetd" "$T/state" "$T/bin" "$T/lib"
trap 'rm -rf "$T"' EXIT
FAIL=0
check() { if eval "$1"; then echo "   ✓ $2"; else echo "   ✗ $2"; FAIL=1; fi; }

GREETD_BIN=/usr/sbin/greetd
if [ ! -x "$GREETD_BIN" ]; then
    echo "   – nincs $GREETD_BIN ezen a gépen: a dm-guard próbák kihagyva (a Pi-n fut)"
    exit 0
fi
LINK="$T/etc/systemd/system/display-manager.service"
DMF="$T/etc/X11/default-display-manager"
GCFG="$T/etc/greetd/config.toml"
printf '[terminal]\nvt = 7\n\n[initial_session]\ncommand = "/opt/pi5-touch-home/start-session"\nuser = "u"\n' > "$GCFG"
for u in greetd gdm3; do printf '[Unit]\n[Install]\nAlias=display-manager.service\n' > "$T/lib/$u.service"; done
: > "$T/log"
echo 0 > "$T/sysctl_fail"
printf 'gdm3\n' > "$T/debconf"

# Ál systemctl: enable --force X.service → az alias átírása (mint a valódi)
cat > "$T/bin/systemctl" <<EOF
#!/bin/sh
echo "systemctl \$*" >> "$T/log"
[ "\$(cat "$T/sysctl_fail")" = 1 ] && exit 1
if [ "\$1" = enable ] && [ "\$2" = --force ]; then
    ln -sfn "$T/lib/\$3" "$LINK"; exit 0
fi
exit 0
EOF
# Ál debconf: a greetd sablonja regisztrálva, az érték a $T/debconf fájlban
cat > "$T/bin/debconf-show" <<EOF
#!/bin/sh
[ "\$1" = greetd ] || exit 0
echo "  greetd/daemon_name: /usr/sbin/greetd"
echo "* shared/default-x-display-manager: \$(cat "$T/debconf")"
EOF
cat > "$T/bin/debconf-set-selections" <<EOF
#!/bin/sh
read -r own q typ val
echo "debconf-set \$own \$q \$typ \$val" >> "$T/log"
[ "\$q" = shared/default-x-display-manager ] && echo "\$val" > "$T/debconf"
exit 0
EOF
cat > "$T/bin/logger" <<EOF
#!/bin/sh
echo "logger \$*" >> "$T/log"
EOF
chmod +x "$T/bin/"*

# A gdm3.postinst display-manager része (Ubuntu gdm3 51.0-0ubuntu1.2), homokozó útvonalakkal:
# a /etc/X11/default-display-manager alapján írja a display-manager.service aliast
gdm3_postinst() {
    local svc
    if [ -e "$DMF" ]; then
        svc="$T/lib/$(basename "$(cat "$DMF")").service"
        if [ -h "$LINK" ] && [ "$(readlink "$LINK")" = /dev/null ]; then
            echo "Display manager service is masked" >&2
        elif [ -e "$svc" ]; then
            ln -sf "$svc" "$LINK"
        else
            rm -f "$LINK"
        fi
    else
        rm -f "$LINK"
    fi
}
# A dpkg utóhook parancsa a config.sh-ból (apt.conf DPkg::Post-Invoke), a homokozó root segéddel
HOOK_CMD="$(sed -n 's/^DPkg::Post-Invoke { "\(.*\)"; };$/\1/p' "$R/config.sh")"
HOOK_CMD="${HOOK_CMD//\/opt\/pi5-touch-home\/pi5-touch-home-root/$T/rt}"
run_hook() { sh -c "$HOOK_CMD"; }
# shellcheck disable=SC2329  # a check() eval-lel hívja
dm_target() { basename "$(readlink "$LINK" 2>/dev/null)" 2>/dev/null; }

sed -e "s#^STATE=.*#STATE=$T/state#" \
    -e "s#^SYSCTL=.*#SYSCTL=$T/bin/systemctl#" \
    -e "s#^DM_LINK=.*#DM_LINK=$LINK#" \
    -e "s#^DM_DEFAULT_FILE=.*#DM_DEFAULT_FILE=$DMF#" \
    -e "s#^GREETD_CFG=.*#GREETD_CFG=$GCFG#" \
    -e "s#^DEBCONF_SHOW=.*#DEBCONF_SHOW=$T/bin/debconf-show#" \
    -e "s#^DEBCONF_SET=.*#DEBCONF_SET=$T/bin/debconf-set-selections#" \
    -e "s#^LOGGER=.*#LOGGER=$T/bin/logger#" \
    "$S/pi5-touch-home-root" > "$T/rt"
chmod +x "$T/rt"

echo "== 1. A hook telepítése (config.sh) és eltávolítása (uninstall)"
check "[ -n \"\$HOOK_CMD\" ] && grep -q 'dm-guard apt' <<< \"\$HOOK_CMD\"" "config.sh: DPkg::Post-Invoke hook a dm-guard-dal"
check "grep -q '^DM_HOOK=/etc/apt/apt.conf.d/99pi5-touch-home-display-manager' '$R/config.sh'" "config.sh: /etc/apt/apt.conf.d/99pi5-touch-home-display-manager"
check "grep -q 'pi5-touch-home-root\" dm-guard config' '$R/config.sh'" "config.sh: telepítéskor azonnali dm-guard"
check "grep -q 'timeout 120' <<< \"\$HOOK_CMD\" && grep -q '|| true; fi' <<< \"\$HOOK_CMD\"" "a hook időkorlátos, és soha nem buktatja el az aptot"
if command -v apt-config >/dev/null 2>&1; then
    sed -n "/^cat > \"\$DM_HOOK.pth-tmp\" <<'EOF'\$/,/^EOF\$/p" "$R/config.sh" | sed '1d;$d' > "$T/99hook"
    check "apt-config -c '$T/99hook' dump 2>/dev/null | grep -q 'DPkg::Post-Invoke'" "apt-config értelmezi a hookfájlt"
fi
U="$S/pi5-touch-home-uninstall"
HOOK_RM="$(grep -n 'rm -f /etc/apt/apt.conf.d/99pi5-touch-home-display-manager' "$U" | head -n1 | cut -d: -f1)"
GDM_EN="$(grep -n 'systemctl enable --force gdm3.service' "$U" | head -n1 | cut -d: -f1)"
APT_RM="$(grep -n 'apt-get -y remove --purge' "$U" | head -n1 | cut -d: -f1)"
check "[ -n '$HOOK_RM' ] && [ -n '$GDM_EN' ] && [ '$HOOK_RM' -lt '$GDM_EN' ] && [ '$HOOK_RM' -lt '$APT_RM' ]" "uninstall: a hook törlése a gdm3 visszakapcsolás és a csomageltávolítás előtt"
check "grep -q 'printf .%s.n. /usr/sbin/gdm3 > /etc/X11/default-display-manager' '$U'" "uninstall: a default-display-manager is vissza a gdm3-ra"
check "grep -q '^systemctl enable --force greetd' '$R/setup.sh' && grep -q '/usr/sbin/greetd > /etc/X11/default-display-manager' '$R/setup.sh'" "setup.sh: enable --force + default-display-manager"
check "! grep -rqE 'unattended-upgrades?[^#]*(disable|remove|purge)|Unattended-Upgrade \"0\"' '$R/config.sh' '$R/setup.sh'" "az unattended-upgrades nincs kikapcsolva"

echo "== 2. gdm3 visszaveszi a display managert → a dpkg utóhook helyreállítja"
ln -sfn "$T/lib/greetd.service" "$LINK"; printf '/usr/sbin/gdm3\n' > "$DMF"; printf 'gdm3\n' > "$T/debconf"
gdm3_postinst
check "[ \"\$(dm_target)\" = gdm3.service ]" "szimulált gdm3 postinst: display-manager.service → gdm3.service"
run_hook; rc=$?
check "[ '$rc' = 0 ]" "a hook kilépési kódja 0"
check "[ \"\$(dm_target)\" = greetd.service ]" "hook után: display-manager.service → greetd.service"
check "[ \"\$(cat '$DMF')\" = /usr/sbin/greetd ]" "hook után: /etc/X11/default-display-manager = /usr/sbin/greetd"
check "[ \"\$(cat '$T/debconf')\" = greetd ]" "hook után: debconf shared/default-x-display-manager = greetd"
check "grep -q 'greetd visszaállítva (apt):.*gdm3.service -> greetd.service' '$T/state/display-manager.log'" "naplósor: /var/lib/pi5-touch-home/display-manager.log"
check "grep -q 'logger -t pi5-touch-home-dm' '$T/log'" "naplósor: journal (logger -t pi5-touch-home-dm)"
gdm3_postinst
check "[ \"\$(dm_target)\" = greetd.service ]" "gyökérok: a következő gdm3 postinst már magától a greetd-t hagyja"
: > "$T/log"; OUT="$("$T/rt" dm-guard apt)"
check "[ \"\$OUT\" = ok ] && ! grep -q 'systemctl' '$T/log' && ! grep -q 'debconf-set' '$T/log'" "rendben lévő állapotnál nem nyúl semmihez (ok)"

echo "== 3. Szélső esetek"
printf '/usr/sbin/gdm3\n' > "$DMF"; rm -f "$LINK"
"$T/rt" dm-guard config >/dev/null
check "[ \"\$(dm_target)\" = greetd.service ] && [ \"\$(cat '$DMF')\" = /usr/sbin/greetd ]" "hiányzó alias + gdm3 fájl → visszaállítva"
ln -sfn /dev/null "$LINK"; printf '/usr/sbin/gdm3\n' > "$DMF"
OUT="$("$T/rt" dm-guard apt)"
check "[ \"\$OUT\" = masked ] && [ \"\$(readlink '$LINK')\" = /dev/null ]" "maszkolt display-manager.service: nem nyúl hozzá"
ln -sfn "$T/lib/gdm3.service" "$LINK"; cp "$GCFG" "$T/gcfg.bak"; printf '[terminal]\nvt = 7\n' > "$GCFG"
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT="$("$T/rt" dm-guard apt)"
check "[ \"\$OUT\" = skip ] && [ \"\$(dm_target)\" = gdm3.service ]" "nincs Pi5 Touch Home greetd belépés (eltávolítva): nem írja vissza"
cp "$T/gcfg.bak" "$GCFG"
echo 1 > "$T/sysctl_fail"
"$T/rt" dm-guard apt >/dev/null 2>&1; rc=$?
check "[ '$rc' = 2 ] && grep -q 'HIBA: a display-manager.service nem állítható vissza' '$T/state/display-manager.log'" "sikertelen enable: kilépési kód 2 + naplósor"
run_hook; rc=$?
check "[ '$rc' = 0 ]" "…a dpkg utóhook ekkor is 0-val tér vissza (az apt nem bukik el)"
echo 0 > "$T/sysctl_fail"
"$T/rt" dm-guard 'rossz;x' >/dev/null 2>&1; rc=$?
check "[ '$rc' = 64 ]" "érvénytelen paraméter → 64"
"$T/rt" dm-guard apt extra >/dev/null 2>&1; rc=$?
check "[ '$rc' = 64 ]" "túl sok paraméter → 64"
"$T/rt" dm-guard >/dev/null
check "[ \"\$(dm_target)\" = greetd.service ]" "paraméter nélkül (manual) is helyreállít"
for _ in $(seq 1 230); do echo "x" >> "$T/state/display-manager.log"; done
ln -sfn "$T/lib/gdm3.service" "$LINK"; "$T/rt" dm-guard apt >/dev/null
check "[ \"\$(wc -l < '$T/state/display-manager.log')\" -le 201 ]" "a napló nem nő korlátlanul"

echo "== 4. pi5-touch-home-check: felismerés és javító mód"
mkdir -p "$T/app"; cp "$T/rt" "$T/app/pi5-touch-home-root"
HOOKF="$T/etc/99pi5-touch-home-display-manager"
sed -e "s#^APP=.*#APP=$T/app#" \
    -e "s#^DM_LINK=.*#DM_LINK=$LINK#" \
    -e "s#^DM_DEFAULT_FILE=.*#DM_DEFAULT_FILE=$DMF#" \
    -e "s#^DM_HOOK=.*#DM_HOOK=$HOOKF#" \
    -e "s#^DEBCONF_SHOW=.*#DEBCONF_SHOW=$T/bin/debconf-show#" \
    -e "s#^SUDO_N=.*#SUDO_N=()#" \
    -e "s#\$H/pi5-touch-home/config.sh#$T/nincs/config.sh#g" \
    "$S/pi5-touch-home-check" > "$T/chk"
check "bash -n '$T/chk'" "a homokozó check szintaxisa rendben"
# gdm3 visszaveszi (alias + fájl + debconf), hook nincs
ln -sfn "$T/lib/gdm3.service" "$LINK"; printf '/usr/sbin/gdm3\n' > "$DMF"; printf 'gdm3\n' > "$T/debconf"; rm -f "$HOOKF"
O="$(bash "$T/chk" --no-fix 2>&1)"
check "grep -q '\\[HIBA\\].*display-manager.service nem a greetd-re, hanem erre mutat: gdm3.service' <<< \"\$O\"" "check: kiírja, hogy a gdm3.service-re mutat"
check "grep -q '\\[HIBA\\].*default-display-manager értéke: /usr/sbin/gdm3' <<< \"\$O\"" "check: a /etc/X11/default-display-manager hibás értéke"
check "grep -q '\\[FIGYELEM\\].*debconf shared/default-x-display-manager = gdm3' <<< \"\$O\"" "check: debconf alapérték gdm3 → figyelmeztetés"
check "grep -q '\\[HIBA\\].*Hiányzik a display manager védő apt-hook' <<< \"\$O\"" "check: hiányzó apt-hook"
check "[ \"\$(dm_target)\" = gdm3.service ] && [ \"\$(cat '$DMF')\" = /usr/sbin/gdm3 ]" "--no-fix: semmit nem módosít"
if command -v script >/dev/null 2>&1; then
    : > "$T/state/display-manager.log"
    O="$(printf 'i\nn\n' | script -qec "bash '$T/chk'" /dev/null 2>&1)"
    # shellcheck disable=SC1111  # magyar „…” idézőjel a kiírt szövegben, szándékos
    check "grep -q 'Kész – visszaállítva:.*gdm3.service -> greetd.service' <<< \"\$O\"" "javító mód: „Kész – visszaállítva” (enable --force)"
    check "[ \"\$(dm_target)\" = greetd.service ] && [ \"\$(cat '$DMF')\" = /usr/sbin/greetd ] && [ \"\$(cat '$T/debconf')\" = greetd ]" "javító mód után: alias, default-display-manager és debconf a greetd"
    check "grep -q 'greetd visszaállítva (check)' '$T/state/display-manager.log'" "javító mód: naplósor (check)"
    O="$(printf 'n\n' | script -qec "bash '$T/chk'" /dev/null 2>&1)"
    check "! grep -q 'Visszaállítsam a greetd-t' <<< \"\$O\"" "rendben lévő display managernél nem kérdez rá"
    ln -sfn "$T/lib/gdm3.service" "$LINK"
    O="$(printf 'n\nn\n' | script -qec "bash '$T/chk'" /dev/null 2>&1)"
    # shellcheck disable=SC1111  # magyar „…” idézőjel a kiírt szövegben, szándékos
    check "grep -q 'Visszaállítsam a greetd-t' <<< \"\$O\" && [ \"\$(dm_target)\" = gdm3.service ]" "„n” válaszra nem módosít"
    ln -sfn "$T/lib/greetd.service" "$LINK"
else
    echo "   – nincs script (util-linux): a javító mód (tty) próbája kihagyva"
fi
sed -n "/^cat > \"\$DM_HOOK.pth-tmp\" <<'EOF'\$/,/^EOF\$/p" "$R/config.sh" | sed '1d;$d' > "$HOOKF"
O="$(bash "$T/chk" --no-fix 2>&1)"
check "grep -q '\\[OK\\].*display-manager.service → greetd.service' <<< \"\$O\" && grep -q '\\[OK\\].*default-display-manager = /usr/sbin/greetd' <<< \"\$O\" && grep -q '\\[OK\\].*apt-hook a helyén' <<< \"\$O\"" "helyreállítás után a check [OK]"
ln -sfn /dev/null "$LINK"
# shellcheck disable=SC2034  # a check() eval-lel olvassa
O="$(bash "$T/chk" --no-fix 2>&1)"
check "grep -q '\\[HIBA\\].*maszkolva' <<< \"\$O\"" "maszkolt alias: [HIBA], automatikus javítás nélkül"
check "grep -q 'dm-guard check' '$S/pi5-touch-home-check'" "a check javító módja a root segéd dm-guard-ját hívja"

echo
[ "$FAIL" = 0 ] && echo "MINDEN RENDBEN" || echo "VOLT HIBA"
exit "$FAIL"
