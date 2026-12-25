#!/bin/bash
# A pi5-touch-home-ssh-sync.service indítási sorrendjének próbája – root NÉLKÜL, a valódi
# rendszer érintése nélkül (systemd-analyze verify a homokozóba kivágott egységfájllal).
# A régi egység (DefaultDependencies=yes + Before=ssh.socket) körbeérő sorrendet adott:
#   ssh.socket → ssh-sync → basic.target → sockets.target → ssh.socket
#   bash tests/test-ssh-sync-order.sh
set -u
D="$(cd "$(dirname "$0")" && pwd)"
if [ -f "$D/config.sh" ]; then R="$D"; else R="$D/.."; fi
T="${TMPDIR:-/tmp}/pth-ssh-order.$$"
rm -rf "$T"; mkdir -p "$T/new" "$T/old"
trap 'rm -rf "$T"' EXIT
FAIL=0
check() { if eval "$1"; then echo "   ✓ $2"; else echo "   ✗ $2"; FAIL=1; fi; }
UNIT=pi5-touch-home-ssh-sync.service

# Az egység kivágása a config.sh heredocjából
sed -n "/^cat > \/etc\/systemd\/system\/$UNIT <<'EOF'\$/,/^EOF\$/p" "$R/config.sh" | sed '1d;$d' > "$T/new/$UNIT"
# A régi (hibás) változat: a korai-egység sorok nélkül, a régi Before= sorral
sed -e '/^DefaultDependencies=no$/d' -e '/^After=sysinit.target/d' -e '/^Conflicts=shutdown.target$/d' \
    -e 's/^Before=.*/Before=ssh.service ssh.socket/' "$T/new/$UNIT" > "$T/old/$UNIT"

echo "== 1. Az egységfájl"
N="$T/new/$UNIT"
check "[ -s '$N' ]" "kivágva a config.sh-ból"
check "grep -qx 'DefaultDependencies=no' '$N'" "DefaultDependencies=no (nincs automatikus After=basic.target)"
check "grep -q '^Before=.*ssh.socket' '$N' && grep -q '^Before=.*ssh.service' '$N'" "az ssh.socket és az ssh.service előtt fut (a drop-in az sshd előtt a helyén)"
check "grep -q '^After=sysinit.target' '$N'" "sysinit.target után (helyi fájlrendszerek, /run/sshd)"
check "grep -qx 'Conflicts=shutdown.target' '$N' && grep -q '^Before=.*shutdown.target' '$N'" "leállításkor a szokásos Conflicts/Before=shutdown.target"
check "! grep -qE '^(Requires|Requisite|BindsTo)=.*ssh' '$N'" "nem köti az SSH-t magához (hibájánál is indul az SSH)"
check "! grep -qE '^After=.*(basic|sockets|network)' '$N'" "nincs After= basic / sockets / network targetre"

echo "== 2. systemd-analyze verify (rendszerindítás-szerű tranzakció)"
if ! command -v systemd-analyze >/dev/null 2>&1; then
    echo "   – systemd-analyze nincs, kihagyva"
else
    for d in new old; do
        # A verify a parancs meglétét is nézi; telepítetlen gépen (CI) ez nem a sorrend hibája
        sed -i 's|^ExecStart=.*|ExecStart=/bin/true|' "$T/$d/$UNIT"
        # A próba-target ugyanazt húzza be, mint az indítás: basic.target, ssh.socket, ssh-sync
        printf '[Unit]\nDescription=pth probe\nWants=basic.target sockets.target ssh.socket ssh.service %s\nAfter=basic.target\n' "$UNIT" > "$T/$d/pth-boot-probe.target"
        printf '[Unit]\nDescription=pth probe multi-user\nWants=multi-user.target ssh.socket %s\nAfter=multi-user.target\n' "$UNIT" > "$T/$d/pth-boot-probe2.target"
        systemd-analyze verify --man=no "$T/$d/pth-boot-probe.target" "$T/$d/$UNIT" > "$T/$d.out" 2>&1
        systemd-analyze verify --man=no "$T/$d/pth-boot-probe2.target" "$T/$d/$UNIT" >> "$T/$d.out" 2>&1
        systemd-analyze verify --man=no "$T/$d/$UNIT" >> "$T/$d.out" 2>&1
    done
    check "! grep -q 'ordering cycle' '$T/new.out'" "új egység: nincs ordering cycle"
    check "! grep -qE 'ssh.socket/start deleted|$UNIT/start deleted' '$T/new.out'" "új egység: egy job sem törlődik"
    check "! grep -q '$UNIT:' '$T/new.out'" "új egység: nincs rá vonatkozó figyelmeztetés"
    # A systemd a kört változó ponttól írja ki, az egységünk ezért néha csak a „dependency” sorban van
    check "grep -q 'ordering cycle' '$T/old.out' && grep 'Found dependency on\|ordering cycle' '$T/old.out' | grep -q '$UNIT'" "kontroll: a régi egységnél a teszt kimutatja a körbeérést"
    grep -h "ordering cycle\|$UNIT:" "$T/new.out" | sed 's/^/     /'
fi

echo
[ "$FAIL" = 0 ] && echo "MINDEN RENDBEN" || echo "VOLT HIBA"
exit "$FAIL"
