#!/bin/bash
# A pi5-touch-home-root SSH parancsainak homokozós próbája a Pi-n, root NÉLKÜL,
# a valódi /etc/ssh, systemd és ~/.ssh/authorized_keys érintése nélkül!
set -u
T=$HOME/.cache/pi5-touch-home-test/ssh
rm -rf "$T"
mkdir -p "$T/state" "$T/sshd.d" "$T/home/.ssh" "$T/bin"

echo "1" > "$T/ssh_active"
echo "0" > "$T/sshd_t_fail"
: > "$T/log"

cat > "$T/bin/systemctl" <<EOF
#!/bin/sh
echo "systemctl \$*" >> "$T/log"
case "\$1" in
    is-active)
        [ "\$(cat "$T/ssh_active")" = "1" ] && exit 0 || exit 3 ;;
    cat)
        exit 0 ;;
    enable)
        echo "1" > "$T/ssh_active"; exit 0 ;;
    disable)
        echo "0" > "$T/ssh_active"; exit 0 ;;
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
        [ "\$(cat "$T/sshd_t_fail")" = "1" ] && exit 1 || exit 0 ;;
    -T)
        echo "passwordauthentication yes"
        exit 0 ;;
esac
exit 0
EOF

cat > "$T/bin/systemd-run" <<EOF
#!/bin/sh
echo "systemd-run \$*" >> "$T/log"
exit 0
EOF
chmod +x "$T/bin/systemctl" "$T/bin/sshd" "$T/bin/systemd-run"

ROOT_SRC="$(dirname "$0")/src/pi5-touch-home-root"
[ -f "$ROOT_SRC" ] || ROOT_SRC="$(dirname "$0")/pi5-touch-home-root"
[ -f "$ROOT_SRC" ] || ROOT_SRC="$(dirname "$0")/../src/pi5-touch-home-root"

sed -e "s#^STATE=.*#STATE=$T/state#" \
    -e "s#^SSHD_DROPIN=.*#SSHD_DROPIN=$T/sshd.d/10-pi5-touch-home.conf#" \
    -e "s#^SSHD_BIN=.*#SSHD_BIN=$T/bin/sshd#" \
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
step "ssh status (kikapcsolva)" 0 ssh status
check "echo '$out' | grep -q 'active=0'" "SSH kikapcsolva"

step "ssh pair-start (kikapcsolt SSH mellett → hiba)" 3 ssh pair-start testuser

step "ssh enable" 0 ssh enable
step "ssh status (visszakapcsolva)" 0 ssh status
check "echo '$out' | grep -q 'active=1'" "SSH visszakapcsolva"

echo "1" > "$T/sshd_t_fail"
step "ssh password on (hibás sshd -t → visszaáll)" 2 ssh password on testuser
check "grep -q '^PasswordAuthentication no$' $T/sshd.d/10-pi5-touch-home.conf" "előző drop-in visszaállt"
echo "0" > "$T/sshd_t_fail"

step "paraméter-ellenőrzés: rossz user" 64 ssh password on 'root;id'
step "paraméter-ellenőrzés: rossz mód" 64 ssh password maybe testuser
step "paraméter-ellenőrzés: rossz alparancs" 64 ssh unknown

echo
[ "$FAIL" = 0 ] && echo "MINDEN RENDBEN (SSH homokozó)" || echo "VOLT HIBA"
exit "$FAIL"
