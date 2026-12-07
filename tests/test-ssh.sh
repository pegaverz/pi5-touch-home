#!/bin/bash
# A pi5-touch-home-root SSH parancsainak homokozós próbája a Pi-n, root NÉLKÜL,
# a valódi /etc/ssh, systemd és ~/.ssh/authorized_keys érintése nélkül!
set -u
T=$HOME/.cache/pi5-touch-home-test/ssh
rm -rf "$T"
mkdir -p "$T/state" "$T/sshd.d" "$T/home/.ssh" "$T/bin" "$T/run_sshd"

echo "1" > "$T/ssh_active"
echo "0" > "$T/sshd_t_fail"
: > "$T/log"

cat > "$T/bin/systemctl" <<EOF
#!/bin/sh
echo "systemctl \$*" >> "$T/log"
case "\$1" in
    is-active)
        if [ -f "$T/socket_only" ] && [ "\$3" = "ssh.service" ]; then exit 3; fi
        [ "\$(cat "$T/ssh_active")" = "1" ] && exit 0 || exit 3 ;;
    cat)
        [ -f "$T/no_ssh_socket" ] && [ "\$2" = "ssh.socket" ] && exit 1
        exit 0 ;;
    enable)
        echo "1" > "$T/ssh_active"; exit 0 ;;
    disable)
        echo "0" > "$T/ssh_active"
        rm -rf "$T/run_sshd"
        exit 0 ;;
    reload|restart|stop|reset-failed)
        exit 0 ;;
esac
exit 0
EOF

cat > "$T/bin/sshd" <<EOF
#!/bin/sh
echo "sshd \$*" >> "$T/log"
case "\$1" in
    -t)
        [ -d "$T/run_sshd" ] || { echo "Missing privilege separation directory: $T/run_sshd" >&2; exit 255; }
        [ "\$(cat "$T/sshd_t_fail")" = "1" ] && exit 1 || exit 0 ;;
    -T)
        [ -d "$T/run_sshd" ] || { echo "Missing privilege separation directory: $T/run_sshd" >&2; exit 255; }
        echo "passwordauthentication yes"
        exit 0 ;;
esac
exit 0
EOF

echo "0" > "$T/sysrun_fail"
cat > "$T/bin/systemd-run" <<EOF
#!/bin/sh
echo "systemd-run \$*" >> "$T/log"
[ "\$(cat "$T/sysrun_fail")" = "1" ] && exit 1
exit 0
EOF
chmod +x "$T/bin/systemctl" "$T/bin/sshd" "$T/bin/systemd-run"

ROOT_SRC="$(dirname "$0")/src/pi5-touch-home-root"
[ -f "$ROOT_SRC" ] || ROOT_SRC="$(dirname "$0")/pi5-touch-home-root"
[ -f "$ROOT_SRC" ] || ROOT_SRC="$(dirname "$0")/../src/pi5-touch-home-root"

sed -e "s#^STATE=.*#STATE=$T/state#" \
    -e "s#^SSHD_DROPIN=.*#SSHD_DROPIN=$T/sshd.d/10-pi5-touch-home.conf#" \
    -e "s#^SSHD_BIN=.*#SSHD_BIN=$T/bin/sshd#" \
    -e "s#^SSHD_RUN_DIR=.*#SSHD_RUN_DIR=$T/run_sshd#" \
    -e "s#^SYSCTL=.*#SYSCTL=$T/bin/systemctl#" \
    -e "s#^SYSRUN=.*#SYSRUN=$T/bin/systemd-run#" \
    -e "s#^SSH_HOME_OVERRIDE=.*#SSH_HOME_OVERRIDE=$T/home#" \
    -e "s#^SELF_BIN=.*#SELF_BIN=$T/rt#" \
    -e "s#install -d -m 755#mkdir -p#" \
    "$ROOT_SRC" > "$T/rt"

R="bash $T/rt"
FAIL=0
step() {
    local d="$1" want="$2"; shift 2
    out="$($R "$@" 2>&1)"; rc=$?
    # shellcheck disable=SC2015  # az ok/bad/st= ág nem bukhat el, így az A && B || C itt if-then-else
    [ "$rc" = "$want" ] && st=OK || { st="HIBA (rc=$rc, várt $want)"; FAIL=1; }
    printf '%-48s %s | %s\n' "$d" "$st" "$(echo "$out" | tr '\n' ' ')"
}
check() { if eval "$1"; then echo "   ✓ $2"; else echo "   ✗ $2"; FAIL=1; fi; }

step "ssh status (kezdeti)" 0 ssh status
check "echo '$out' | grep -q 'active=1' && echo '$out' | grep -q 'password_auth=yes'" "aktív, jelszó=yes"

step "ssh password off (kulcs nélkül → tiltott)" 3 ssh password off testuser
check "[ ! -f $T/sshd.d/10-pi5-touch-home.conf ]" "nem írt drop-in fájlt"

printf '# megjegyzés\nrossz-kulcs-sor\n' > "$T/home/.ssh/authorized_keys"
step "ssh password off (hibás kulcs → tiltott)" 3 ssh password off testuser

ssh-keygen -q -t ed25519 -N "" -C "teszt@homokozo" -f "$T/tmpkey"
cat "$T/tmpkey.pub" >> "$T/home/.ssh/authorized_keys"

step "ssh password off (érvényes kulccsal)" 0 ssh password off testuser
check "grep -q '^PasswordAuthentication no$' $T/sshd.d/10-pi5-touch-home.conf" "PasswordAuthentication no"
check "grep -q '^KbdInteractiveAuthentication no$' $T/sshd.d/10-pi5-touch-home.conf" "KbdInteractiveAuthentication no"
check "grep -q 'systemctl reload ssh.service' $T/log" "sshd újratöltve"

step "ssh status (jelszó kikapcsolva)" 0 ssh status
check "echo '$out' | grep -q 'password_auth=no'" "password_auth=no"

step "ssh pair-start (10 perc, restore=no)" 0 ssh pair-start testuser
check "grep -q '^PasswordAuthentication yes$' $T/sshd.d/10-pi5-touch-home.conf" "ideiglenes PasswordAuthentication yes"
check "grep -q '^restore=no$' $T/state/ssh-pairing" "restore=no mentve"
check "grep -q 'systemd-run --unit=pi5-touch-home-ssh-pair-close' $T/log" "automatikus visszazáró időzítő ütemezve"

step "ssh status (párosítás alatt)" 0 ssh status
check "echo '$out' | grep -q 'password_auth=yes' && echo '$out' | grep -q 'pairing_restore=no'" "jelszó ideiglenesen engedve"

step "ssh pair-stop (visszazárás)" 0 ssh pair-stop
check "grep -q '^PasswordAuthentication no$' $T/sshd.d/10-pi5-touch-home.conf" "visszaállt PasswordAuthentication no"
check "[ ! -f $T/state/ssh-pairing ]" "párosítási állapot törölve"

step "ssh disable" 0 ssh disable
check "[ ! -d $T/run_sshd ]" "leállításkor a RuntimeDirectory (/run/sshd) eltűnik"
step "ssh status (kikapcsolva)" 0 ssh status
check "echo '$out' | grep -q 'active=0'" "SSH kikapcsolva"

step "ssh pair-start (kikapcsolt SSH mellett → hiba)" 3 ssh pair-start testuser

: > "$T/log"
step "ssh enable (hiányzó /run/sshd + ssh.socket)" 0 ssh enable
step "ssh status (visszakapcsolva)" 0 ssh status
check "echo '$out' | grep -q 'active=1'" "SSH visszakapcsolva"
check "[ -d $T/run_sshd ]" "/run/sshd létrehozva az sshd -t előtt"
check "grep -q 'systemctl enable --now ssh.socket' $T/log && ! grep -q 'systemctl enable --now ssh.service' $T/log" "ssh.socket-tel kapcsolt (nem kényszeríti az ssh.service-t)"

step "ssh disable" 0 ssh disable
touch "$T/no_ssh_socket"; : > "$T/log"
step "ssh enable (ssh.socket nélkül → ssh.service)" 0 ssh enable
check "grep -q 'systemctl enable --now ssh.service' $T/log" "ssh.socket hiányában ssh.service tartalék"
rm -f "$T/no_ssh_socket"

touch "$T/socket_only"; : > "$T/log"
step "ssh password on (csak ssh.socket aktív)" 0 ssh password on testuser
check "! grep -qE 'systemctl (reload|restart) ssh.service' $T/log" "csak ssh.socket mellett nem indít feleslegesen ssh.service-t"
step "ssh password off (visszaállítás)" 0 ssh password off testuser
rm -f "$T/socket_only"

echo "1" > "$T/sshd_t_fail"
step "ssh password on (hibás sshd -t → visszaáll)" 2 ssh password on testuser
check "grep -q '^PasswordAuthentication no$' $T/sshd.d/10-pi5-touch-home.conf" "előző drop-in visszaállt"
echo "0" > "$T/sshd_t_fail"

echo "== 4.4 SSH párosítás és sshd alapbeállítások =="
D="$T/sshd.d/10-pi5-touch-home.conf"
check "grep -q '^PermitRootLogin no$' $D" "PermitRootLogin no a drop-inben"

echo "1" > "$T/sysrun_fail"
step "pair-start (systemd-run hiba → nem marad nyitva)" 2 ssh pair-start testuser
check "grep -q '^PasswordAuthentication no$' $D && [ ! -f $T/state/ssh-pairing ]" "azonnal visszazárva, párosítási állapot törölve"
echo "0" > "$T/sysrun_fail"

step "pair-start (restore=no)" 0 ssh pair-start testuser
step "ssh disable párosítás közben" 0 ssh disable
check "grep -q '^PasswordAuthentication no$' $D && grep -q '^PermitRootLogin no$' $D" "a korábbi (jelszó nélküli) állapot visszaállt"
check "[ ! -f $T/state/ssh-pairing ]" "párosítási állapot törölve"
step "ssh enable (visszakapcsolás)" 0 ssh enable testuser
check "grep -q '^PasswordAuthentication no$' $D" "jelszó továbbra is kikapcsolva"

step "pair-start (indításkori teszthez)" 0 ssh pair-start testuser
sed -i "s/^until=.*/until=$(( $(date +%s) - 5 ))/" "$T/state/ssh-pairing"
: > "$T/log"
step "ssh sync (lejárt párosítás, pl. újraindítás után)" 0 ssh sync
check "grep -q '^PasswordAuthentication no$' $D && [ ! -f $T/state/ssh-pairing ]" "lejárt párosítás lezárva"
step "pair-start (élő párosítás)" 0 ssh pair-start testuser
sed -i "s/^until=.*/until=$(( $(date +%s) + 300 ))/" "$T/state/ssh-pairing"
: > "$T/log"
step "ssh sync (élő párosítás → időzítő újra)" 0 ssh sync
check "grep -q -- '--on-active=\\(29[0-9]\\|300\\)s' $T/log && [ -f $T/state/ssh-pairing ]" "a hátralévő időre újraütemezve"
echo "1" > "$T/sysrun_fail"
step "ssh sync (élő, de időzítő hiba → lezár)" 0 ssh sync
check "grep -q '^PasswordAuthentication no$' $D && [ ! -f $T/state/ssh-pairing ]" "időzítő nélkül nem marad nyitva"
echo "0" > "$T/sysrun_fail"

rm -f "$D"; : > "$T/log"
step "ssh sync (nincs drop-in: meglévő telepítés)" 0 ssh sync
check "grep -q '^PermitRootLogin no$' $D && ! grep -qi 'PasswordAuthentication' $D" "csak PermitRootLogin no, a jelszó-beállítás nem változik"
check "grep -q 'systemctl reload ssh.service' $T/log && ! grep -q 'systemctl restart ssh' $T/log" "reload (a meglévő kapcsolatok maradnak), nem restart"
: > "$T/log"
step "ssh sync (ismételten)" 0 ssh sync
check "! grep -q 'reload' $T/log" "változás nélkül nincs újratöltés"

step "ssh disable" 0 ssh disable
step "ssh enable (van kulcs, nincs jelszó-beállítás)" 0 ssh enable testuser
check "grep -q '^PasswordAuthentication no$' $D && grep -q '^PermitRootLogin no$' $D" "alapból kulcsos belépés (jelszó tiltva)"
step "ssh password on" 0 ssh password on testuser
step "ssh disable" 0 ssh disable
step "ssh enable (jelszó kifejezetten bekapcsolva)" 0 ssh enable testuser
check "grep -q '^PasswordAuthentication yes$' $D" "a felhasználó választása marad"
rm -f "$D"; mv "$T/home/.ssh/authorized_keys" "$T/ak.bak"
step "ssh disable" 0 ssh disable
step "ssh enable (nincs kulcs)" 0 ssh enable testuser
check "! grep -qi 'PasswordAuthentication' $D" "kulcs nélkül a jelszavas belépés nem tiltódik le"
mv "$T/ak.bak" "$T/home/.ssh/authorized_keys"

echo "== 4.4 valódi sshd homokozóban (root nélkül): a nyitott kulcsos kapcsolat nem szakad meg =="
if [ -x /usr/sbin/sshd ]; then
    S="$T/realsshd"; mkdir -p "$S"
    P=$(( 22200 + RANDOM % 700 ))
    ssh-keygen -q -t ed25519 -N "" -f "$S/hostkey"
    ssh-keygen -q -t ed25519 -N "" -f "$S/client"
    cp "$S/client.pub" "$S/auth"
    rm -f "$D"
    cat > "$S/sshd_config" <<EOF
Include $T/sshd.d/*.conf
Port $P
ListenAddress 127.0.0.1
HostKey $S/hostkey
PidFile $S/sshd.pid
AuthorizedKeysFile $S/auth
StrictModes no
UsePAM no
EOF
    /usr/sbin/sshd -f "$S/sshd_config" -E "$S/sshd.log"
    sleep 1
    SSHC="ssh -F /dev/null -p $P -i $S/client -o IdentitiesOnly=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o BatchMode=yes -o ConnectTimeout=5 127.0.0.1"
    $SSHC 'echo kapcsolat; sleep 12; echo meg-el' > "$S/long.out" 2>"$S/long.err" &
    LONG=$!
    sleep 2
    check "grep -q kapcsolat $S/long.out" "kulcsos kapcsolat felépült (a változtatás előtt)"
    step "ssh sync (meglévő telepítés átállása)" 0 ssh sync
    step "ssh password off (kulccsal)" 0 ssh password off testuser
    step "ssh enable" 0 ssh enable testuser
    check "/usr/sbin/sshd -t -f $S/sshd_config" "a valódi sshd elfogadja a drop-int (sshd -t)"
    kill -HUP "$(cat "$S/sshd.pid")"   # = systemctl reload ssh.service
    sleep 1
    check "$SSHC 'echo uj-ok' 2>/dev/null | grep -q uj-ok" "új kulcsos belépés újratöltés után is működik"
    check "/usr/sbin/sshd -T -f $S/sshd_config 2>/dev/null | grep -qix 'passwordauthentication no'" "sshd -T: passwordauthentication no"
    check "/usr/sbin/sshd -T -f $S/sshd_config 2>/dev/null | grep -qix 'permitrootlogin no'" "sshd -T: permitrootlogin no"
    wait "$LONG"
    check "grep -q meg-el $S/long.out" "a már nyitott kulcsos kapcsolat végig megmaradt"
    kill "$(cat "$S/sshd.pid")" 2>/dev/null || true
else
    echo "   (nincs /usr/sbin/sshd – kihagyva)"
fi

echo "== .pub beolvasás: csak a kanonikus 'típus blob megjegyzés' sor (4.2) =="
PUBDIR="$T/lib/SSH"
mkdir -p "$PUBDIR" "$T/imp"
ssh-keygen -q -t ed25519 -N "" -C "jo@gep" -f "$T/k1"
ssh-keygen -q -t ed25519 -N "" -C "opcios" -f "$T/k2"
ssh-keygen -q -t ed25519 -N "" -C "env" -f "$T/k3"
ssh-keygen -q -t ed25519 -N "" -C "tipus" -f "$T/k4"
B1="$(cut -d' ' -f2 "$T/k1.pub")"; B2="$(cut -d' ' -f2 "$T/k2.pub")"
B3="$(cut -d' ' -f2 "$T/k3.pub")"; B4="$(cut -d' ' -f2 "$T/k4.pub")"
printf 'ssh-ed25519 %s jo@gep   extra\tszó\n' "$B1" > "$PUBDIR/jo.pub"
printf 'command="id",no-pty ssh-ed25519 %s opcios\n' "$B2" > "$PUBDIR/opcios.pub"
printf 'environment="LD_PRELOAD=/tmp/x" ssh-ed25519 %s env\nfrom="*" ssh-ed25519 %s env2\n' "$B3" "$B3" > "$PUBDIR/env.pub"
printf 'ssh-rsa %s tipus\n' "$B4" > "$PUBDIR/tipus.pub"
ln -s "$T/k4.pub" "$PUBDIR/symlink.pub"
SRC_DIR="$(cd "$(dirname "$ROOT_SRC")" && pwd)"
PYOUT="$(python3 -I - "$SRC_DIR" "$PUBDIR" "$T/imp/authorized_keys" "$T/imp/meta.json" <<'PY' 2>&1
import sys
sys.path.insert(0, sys.argv[1])
import services_ui as s
r = s.import_pub_keys_from_dir(sys.argv[2], sys.argv[3], sys.argv[4])
print("added=%d invalid=%s" % (r["added"], ",".join(sorted(r["invalid_files"]))))
PY
)"
echo "   $PYOUT"
check "echo '$PYOUT' | grep -q '^added=1 invalid=env.pub,opcios.pub,tipus.pub$'" "csak a kanonikus kulcs került be (3 fájl elutasítva)"
check "[ \"\$(cat $T/imp/authorized_keys)\" = \"ssh-ed25519 $B1 jo@gep extra szó\" ]" "a kiírt sor kanonikus (megjegyzés tisztítva, tab nélkül)"
check "! grep -q 'command=\|environment=\|from=' $T/imp/authorized_keys" "nincs opciós sor az authorized_keys-ben"
check "! grep -q '$B4' $T/imp/authorized_keys" "symlinkelt / típus-eltérő kulcs kihagyva"
check "[ -f $PUBDIR/opcios.pub ] && [ -f $PUBDIR/beolvasva/jo.pub ]" "elutasított fájl a helyén, a jó áthelyezve"

step "paraméter-ellenőrzés: rossz user" 64 ssh password on 'root;id'
step "paraméter-ellenőrzés: rossz mód" 64 ssh password maybe testuser
step "paraméter-ellenőrzés: rossz alparancs" 64 ssh unknown

echo
[ "$FAIL" = 0 ] && echo "MINDEN RENDBEN (SSH homokozó)" || echo "VOLT HIBA"
exit "$FAIL"
