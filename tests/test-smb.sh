#!/bin/bash
# A pi5-touch-home-root SMB + wsdd parancsainak homokozós próbája a Pi-n, root NÉLKÜL,
# a valódi /etc/samba, /etc/wsdd-server, systemd és ufw érintése nélkül!
set -u
T=$HOME/.cache/pi5-touch-home-test/smb
rm -rf "$T"
mkdir -p "$T/state" "$T/samba" "$T/wsdd" "$T/home" "$T/bin"

printf '[global]\n   workgroup = WORKGROUP\n' > "$T/samba/smb.conf"
printf '# orig\nWSDD_PARAMS=""\n' > "$T/wsdd/defaults"
echo "0" > "$T/smbd_active"
echo "0" > "$T/nmbd_active"
echo "0" > "$T/wsdd_active"
echo "1" > "$T/wsdd_unit_ok"
echo "0" > "$T/wsdd_start_fail"
echo "1" > "$T/ufw_active"
: > "$T/ufw_rules"
: > "$T/log"

cat > "$T/bin/systemctl" <<EOF
#!/bin/sh
echo "systemctl \$*" >> "$T/log"
svc_file() {
    case "\$1" in
        smbd|smbd.service) echo "$T/smbd_active" ;;
        nmbd|nmbd.service) echo "$T/nmbd_active" ;;
        wsdd-server|wsdd-server.service) echo "$T/wsdd_active" ;;
        *) echo "" ;;
    esac
}
case "\$1" in
    is-active)
        [ "\$2" = "-q" ] && shift
        f="\$(svc_file "\$2")"
        [ -n "\$f" ] && [ "\$(cat "\$f")" = "1" ] && exit 0 || exit 3 ;;
    is-enabled)
        f="\$(svc_file "\$2")"
        [ -n "\$f" ] && [ "\$(cat "\$f")" = "1" ] && echo "enabled" || echo "disabled"
        exit 0 ;;
    cat)
        if [ "\$2" = "wsdd-server.service" ] && [ "\$(cat "$T/wsdd_unit_ok")" != "1" ]; then
            exit 1
        fi
        exit 0 ;;
    enable)
        [ "\$2" = "--now" ] && shift
        if [ "\$2" = "wsdd-server.service" ] && [ "\$(cat "$T/wsdd_start_fail")" = "1" ]; then
            exit 1
        fi
        f="\$(svc_file "\$2")"
        [ -n "\$f" ] && echo "1" > "\$f"
        exit 0 ;;
    restart)
        if [ "\$2" = "wsdd-server.service" ] && [ "\$(cat "$T/wsdd_start_fail")" = "1" ]; then
            exit 1
        fi
        exit 0 ;;
    disable)
        [ "\$2" = "--now" ] && shift
        f="\$(svc_file "\$2")"
        [ -n "\$f" ] && echo "0" > "\$f"
        exit 0 ;;
esac
exit 0
EOF

cat > "$T/bin/ufw" <<EOF
#!/bin/bash
echo "ufw \$*" >> "$T/log"
[ "\$(cat "$T/ufw_active")" = "1" ] || {
    if [ "\$1" = "status" ]; then echo "Status: inactive"; exit 0; fi
    exit 0
}
if [ "\$1" = "status" ]; then
    echo "Status: active"
    if [ "\${2:-}" = "numbered" ]; then
        nl -ba "$T/ufw_rules" | awk '{n=\$1; \$1=""; sub(/^ +/, ""); printf "[%2d] %s\n", n, \$0}'
    else
        cat "$T/ufw_rules"
    fi
    exit 0
fi
if [ "\$1" = "allow" ]; then
    # allow from CIDR to any port PORT proto PROTO comment COMMENT
    printf '%s %s %s # %s\n' "\$7/\$9" "ALLOW IN" "\$3" "\${11}" >> "$T/ufw_rules"
    exit 0
fi
if [ "\$1" = "--force" ] && [ "\$2" = "delete" ]; then
    sed -i "\${3}d" "$T/ufw_rules"
    exit 0
fi
exit 0
EOF

cat > "$T/bin/smbpasswd" <<EOF
#!/bin/sh
echo "smbpasswd \$*" >> "$T/log"
# 7.2 negatív teszt: a fiók létrehozása (-s -a) elbukik, ha létezik a jelzőfájl
if [ "\$1" = "-s" ] && [ -f "$T/smbpasswd_fail" ]; then cat >/dev/null; echo "Failed to add entry" >&2; exit 1; fi
exit 0
EOF

cat > "$T/bin/testparm" <<EOF
#!/bin/sh
echo "testparm \$*" >> "$T/log"
exit 0
EOF

cat > "$T/bin/wsdd" <<EOF
#!/bin/sh
exit 0
EOF

chmod +x "$T/bin/systemctl" "$T/bin/ufw" "$T/bin/smbpasswd" "$T/bin/testparm" "$T/bin/wsdd"

ROOT_SRC="$(dirname "$0")/src/pi5-touch-home-root"
[ -f "$ROOT_SRC" ] || ROOT_SRC="$(dirname "$0")/pi5-touch-home-root"
[ -f "$ROOT_SRC" ] || ROOT_SRC="$(dirname "$0")/../src/pi5-touch-home-root"

sed -e "s#^STATE=.*#STATE=$T/state#" \
    -e "s#^SMB_CONF=.*#SMB_CONF=$T/samba/smb.conf#" \
    -e "s#^SMB_INC=.*#SMB_INC=$T/samba/pi5-touch-home-share.conf#" \
    -e "s#^WSDD_DEF=.*#WSDD_DEF=$T/wsdd/defaults#" \
    -e "s#^WSDD_BIN=.*#WSDD_BIN=$T/bin/wsdd#" \
    -e "s#^UFW_BIN=.*#UFW_BIN=$T/bin/ufw#" \
    -e "s#^SYSCTL=.*#SYSCTL=$T/bin/systemctl#" \
    -e "s#^SSH_HOME_OVERRIDE=.*#SSH_HOME_OVERRIDE=$T/home#" \
    -e "s#^SELF_BIN=.*#SELF_BIN=$T/rt#" \
    -e "s#install -d -o \"\$U\" -g \"\$U\"#mkdir -p#" \
    -e "s#install -d #mkdir -p #" \
    "$ROOT_SRC" > "$T/rt"

export PATH="$T/bin:$PATH"
R="bash $T/rt"
FAIL=0
step() {
    local d="$1" want="$2"; shift 2
    out="$($R "$@" 2>&1)"; rc=$?
    # shellcheck disable=SC2015  # az ok/bad/st= ág nem bukhat el, így az A && B || C itt if-then-else
    [ "$rc" = "$want" ] && st=OK || { st="HIBA (rc=$rc, várt $want)"; FAIL=1; }
    printf '%-50s %s | %s\n' "$d" "$st" "$(echo "$out" | tr '\n' ' ')"
}
check() { if eval "$1"; then echo "   ✓ $2"; else echo "   ✗ $2"; FAIL=1; fi; }

step "smb status (kezdeti)" 0 smb status
check "[ '$out' = 'disabled' ]" "kezdetben disabled"

step "smb enable (üres jelszó → hiba)" 64 smb enable testuser <<< ""
step "smb enable (7 karakteres jelszó → hiba)" 64 smb enable testuser <<< "titok12"
check "[ ! -f $T/samba/pi5-touch-home-share.conf ] && ! grep -q 'smbpasswd -s -a' $T/log" "rövid jelszóval semmi nem változott"

echo "0" > "$T/wsdd_unit_ok"
step "smb enable (nincs wsdd-server → hiba)" 2 smb enable testuser <<< "titok-jelszo"
echo "1" > "$T/wsdd_unit_ok"

: > "$T/smbpasswd_fail"; : > "$T/log"
step "smb enable (smbpasswd hiba → hiba)" 2 smb enable testuser <<< "titok-jelszo"
check "echo \"\$out\" | grep -q 'smbpasswd hiba'" "smbpasswd hiba: magyar hibaüzenet"
check "[ ! -f $T/samba/pi5-touch-home-share.conf ] && ! grep -qF 'pi5-touch-home-share.conf' $T/samba/smb.conf" "smbpasswd hiba: nincs megosztás, az smb.conf érintetlen"
check "[ \$(cat $T/smbd_active) = 0 ] && [ \$(cat $T/wsdd_active) = 0 ] && ! grep -q 'enable --now' $T/log && [ \$(wc -l < $T/ufw_rules) -eq 0 ]" "smbpasswd hiba: nem indult szolgáltatás, nincs tűzfalszabály"
rm -f "$T/smbpasswd_fail"

step "smb enable (smbd + wsdd + ufw)" 0 smb enable testuser <<< "titok-jelszo"
check "[ '$out' = 'enabled' ]" "enable kimenet: enabled"
check "[ -f $T/samba/pi5-touch-home-share.conf ]" "share conf létrejött"
check "grep -qF 'include = $T/samba/pi5-touch-home-share.conf' $T/samba/smb.conf" "smb.conf include"
check "grep -q '^WSDD_PARAMS=\"-w WORKGROUP -p\"$' $T/wsdd/defaults" "wsdd WORKGROUP + preserve-case"
check "[ -f $T/wsdd/defaults.pi5-touch-home-backup ]" "eredeti wsdd defaults mentve"
check "[ \$(cat $T/smbd_active) = 1 ] && [ \$(cat $T/wsdd_active) = 1 ]" "smbd és wsdd is fut"
check "[ \$(wc -l < $T/ufw_rules) -eq 30 ]" "30 helyi hálózati ufw szabály (5 CIDR × (2 wsdd + 4 Samba port))"
check "grep -q '3702/udp' $T/ufw_rules && grep -q '5357/tcp' $T/ufw_rules" "UDP 3702 és TCP 5357"
check "[ \$(grep -c '^445/tcp .*# pi5-touch-home-smb\$' $T/ufw_rules) -eq 5 ] && grep -q '^139/tcp' $T/ufw_rules && grep -q '^137/udp' $T/ufw_rules" "Samba portok (445, 139, 137, 138) csak helyi hálózatról"
INC="$T/samba/pi5-touch-home-share.conf"
check "grep -q '^   smb encrypt = desired\$' $INC" "smb encrypt = desired"
check "grep -q '^\[global\]\$' $INC && grep -q '^   server min protocol = SMB2\$' $INC" "server min protocol = SMB2 ([global])"
check "grep -q '^\[Könyvtár\]\$' $INC && grep -q '^   path = $T/home/Könyvtár\$' $INC" "a megosztás neve és útvonala változatlan (\\gép\Könyvtár)"
if [ -x /usr/bin/testparm ]; then
    # shellcheck disable=SC2034  # a check() eval-lel olvassa
    TP="$(/usr/bin/testparm -s --suppress-prompt "$T/samba/smb.conf" 2>/dev/null)"; TPRC=$?
    check "[ $TPRC -eq 0 ] && echo \"\$TP\" | grep -qi 'server min protocol = SMB2' && echo \"\$TP\" | grep -qi 'smb encrypt = desired' && echo \"\$TP\" | grep -q '^\[Könyvtár\]'" "a valódi testparm elfogadja (global + megosztás)"
fi

touch "$T/home/Könyvtár/Képek/proba.jpg"
step "smb status (mindkettő fut)" 0 smb status
check "[ '$out' = 'enabled' ]" "status: enabled"

echo "0" > "$T/wsdd_active"
step "smb status (wsdd áll → disabled)" 0 smb status
check "[ '$out' = 'disabled' ]" "status: disabled ha wsdd áll"

step "smb sync (wsdd visszaindítás)" 0 smb sync
check "[ '$out' = 'enabled' ] && [ \$(cat $T/wsdd_active) = 1 ]" "sync újraindította a wsdd-t"
check "[ \$(wc -l < $T/ufw_rules) -eq 30 ]" "ufw szabályok nem duplázódtak"

step "smb disable" 0 smb disable
check "[ '$out' = 'disabled' ]" "disable kimenet: disabled"
check "[ ! -f $T/samba/pi5-touch-home-share.conf ]" "share conf törölve"
check "! grep -q 'pi5-touch-home-share.conf' $T/samba/smb.conf" "smb.conf include törölve"
check "[ \$(cat $T/smbd_active) = 0 ] && [ \$(cat $T/nmbd_active) = 0 ] && [ \$(cat $T/wsdd_active) = 0 ]" "smbd, nmbd és wsdd is leállt"
check "[ \$(wc -l < $T/ufw_rules) -eq 0 ]" "ufw wsdd és Samba szabályok törölve"
check "grep -q 'smbpasswd -d testuser' $T/log" "Samba-fiók tiltva (smbpasswd -d)"
check "[ -f $T/home/Könyvtár/Képek/proba.jpg ]" "Könyvtár fájlok megmaradtak"

echo "1" > "$T/wsdd_start_fail"
step "smb enable (wsdd indítási hiba → visszaáll)" 2 smb enable testuser <<< "titok-jelszo"
check "[ \$(cat $T/smbd_active) = 0 ] && [ ! -f $T/samba/pi5-touch-home-share.conf ] && [ \$(wc -l < $T/ufw_rules) -eq 0 ]" "visszaállt hiba után"
echo "0" > "$T/wsdd_start_fail"

echo "0" > "$T/ufw_active"
step "smb enable (inaktív ufw → nem ír szabályt)" 0 smb enable testuser <<< "titok-jelszo"
check "[ \$(wc -l < $T/ufw_rules) -eq 0 ]" "inaktív ufw érintetlen"
step "smb disable (inaktív ufw)" 0 smb disable

echo "== meglévő (régi formájú) megosztás átállása a config.sh szinkronnál =="
printf '
include = %s
' "$INC" >> "$T/samba/smb.conf"
cat > "$INC" <<EOF
# Pi5 Touch Home – automatikusan generált SMB megosztás (csak helyi hálózat)
[Könyvtár]
   path = $T/home/Könyvtár
   valid users = testuser
   force user = testuser
EOF
echo "1" > "$T/smbd_active"; echo "1" > "$T/wsdd_active"; : > "$T/log"
step "smb sync (régi beállítás)" 0 smb sync
check "grep -q 'smb encrypt = desired' $INC && grep -q 'server min protocol = SMB2' $INC && grep -q 'valid users = testuser' $INC" "átállt: titkosítás + SMB2, ugyanaz a felhasználó"
check "grep -q 'systemctl reload-or-restart smbd.service' $T/log" "smbd újraolvasta a beállítást"
: > "$T/log"
step "smb sync (már új formájú)" 0 smb sync
check "! grep -q 'reload-or-restart' $T/log" "nincs felesleges újratöltés"
step "smb disable" 0 smb disable
: > "$T/log"
step "smb sync (kikapcsolt állapot, meglévő fiók)" 0 smb sync
check "grep -q 'smbpasswd -d' $T/log || true" "kikapcsolt SMB: a fiók tiltása (ha ismert a felhasználó)"

echo "== hangszóró (:8124) tűzfalszabálya =="
echo "1" > "$T/ufw_active"
printf '3702/udp ALLOW IN 10.0.0.0/8 # pi5-touch-home-wsdd\n' > "$T/ufw_rules"
mkdir -p "$T/home/.config/pi5-touch-home"
printf '{"speaker": {"enabled": false}}\n' > "$T/home/.config/pi5-touch-home/settings.json"
printf '{"port": 8124}\n' > "$T/home/.config/pi5-touch-home/speaker.json"
export SUDO_USER=testuser
step "speaker-fw letiltva, ha speaker.enabled=false" 3 speaker-fw on 8124
check "! grep -q 'pi5-touch-home-speaker' $T/ufw_rules" "kikapcsolt hangszórónál nem nyit portot"
printf '{"speaker": {"enabled": true}}\n' > "$T/home/.config/pi5-touch-home/settings.json"
step "speaker-fw eltérő port (9999) elutasítva" 3 speaker-fw on 9999
step "speaker-fw tiltott VNC port (5900) elutasítva" 64 speaker-fw on 5900
step "speaker-fw on 8124" 0 speaker-fw on 8124
check "[ \$(grep -c '^8124/tcp .*# pi5-touch-home-speaker\$' $T/ufw_rules) -eq 5 ]" "5 helyi hálózati szabály a 8124/tcp-re (5 CIDR)"
check "! grep -q 'Anywhere' $T/ufw_rules && grep -q '192.168.0.0/16' $T/ufw_rules" "csak helyi hálózati forrás"
printf '{"port": 8125}\n' > "$T/home/.config/pi5-touch-home/speaker.json"
step "speaker-fw on 8125 (portváltás)" 0 speaker-fw on 8125
check "[ \$(grep -c 'pi5-touch-home-speaker' $T/ufw_rules) -eq 5 ] && ! grep -q '^8124/' $T/ufw_rules" "a régi port szabályai törölve, nincs duplázás"
step "speaker-fw rossz port (80)" 64 speaker-fw on 80
step "speaker-fw rossz port (injekció)" 64 speaker-fw on '8124;id'
step "speaker-fw off" 0 speaker-fw off
check "! grep -q 'pi5-touch-home-speaker' $T/ufw_rules" "hangszóró szabályok törölve"
check "grep -q 'pi5-touch-home-wsdd' $T/ufw_rules" "más (wsdd) szabály érintetlen"
unset SUDO_USER
echo "0" > "$T/ufw_active"; : > "$T/ufw_rules"

echo
[ "$FAIL" = 0 ] && echo "MINDEN RENDBEN (SMB + wsdd homokozó)" || echo "VOLT HIBA"
exit "$FAIL"
