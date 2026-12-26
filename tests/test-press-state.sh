#!/bin/bash
# Érintéses listák: koppintás / görgetés / oldalváltás és visszalépés után nem marad kiemelt
# (sötétkék, :active / :hover) sor. Fej nélküli labwc-ben fut (run-headless.sh), root nélkül.
# Nincs a CI-ben: fej nélküli labwc és valódi GTK-ablakok kellenek hozzá, a Pi-n futtatandó.
#   1. szimulált: a GTK érintés után bent hagyott :active/:hover állapota két soron, majd
#      oldalváltás + visszalépés, görgetés, elengedés → stuck=0, a .on (kiválasztott) változatlan
#   2. valódi kattintás (wlrctl virtuális egér) a Beállítások egy során, visszalépés → stuck=0
# A WiFi / Bluetooth oldal hamis nmcli / bluetoothctl-lel fut (az éles gépen nem keres).
# Utolsó sor: „Eredmény: N OK, M HIBA”.
set -uo pipefail
[ -n "${PTH_PROBE:-}" ] || exec python3 "$(dirname "$0")/probe.py" -- bash "$0" "$@"
T=$HOME/.cache/pi5-touch-home-test
cd "$T" || exit 1
PASS=0; FAIL=0
ok() { PASS=$((PASS + 1)); echo "  OK: $1"; }
bad() { FAIL=$((FAIL + 1)); echo "  HIBA: $1"; }

FB="$T/press-fakebin"; mkdir -p "$FB"
cat > "$FB/nmcli" <<'EOF'
#!/bin/sh
case "$*" in
  *"wifi list"*) printf '*:80:WPA2:TesztHalo\n:60:WPA2:Masik\n:40::Nyilt\n' ;;
  *"con show"*) printf 'TesztHalo\n' ;;
esac
exit 0
EOF
cat > "$FB/bluetoothctl" <<'EOF'
#!/bin/sh
case "$*" in
  "devices"|"devices Paired") printf 'Device 00:11:22:33:44:55 Teszt hangszoro\nDevice 00:11:22:33:44:66 Masik eszkoz\n' ;;
esac
exit 0
EOF
chmod +x "$FB/nmcli" "$FB/bluetoothctl"

PAGES="settings,settings:halozat/wifi,settings:halozat/bluetooth,settings:android/alkalmazasok,settings:szolgaltatasok,settings:szolgaltatasok/ssh,settings:hely_ido/hely,settings:rendszer,settings:rendszer/orajel,apps"
echo "== 1. szimulált bent maradt állapot ($PAGES)"
PRE="export PATH=$FB:\$PATH" WAIT=42 bash run-headless.sh 1920x1080 press-sim.png \
    PTH_TEST_PRESS="$PAGES" > press-sim.out 2>&1
rc=$?
if [ "$rc" -eq 0 ]; then ok "run-headless: nincs kivétel, a launcher fut"
else bad "run-headless rc=$rc"; tail -n 20 press-sim.out; fi
if grep -q '^PRESS done' launcher.log; then ok "a teszt végigfutott"; else bad "a teszt nem futott végig"; fi
IFS=, read -ra PL <<< "$PAGES"
for p in "${PL[@]}"; do
    for step in oldalvaltas gorgetes elengedes; do
        L="$(grep -m1 "^PRESS page=$p step=$step " launcher.log || true)"
        if [ -z "$L" ]; then bad "$p / $step: nincs eredmény"; continue; fi
        rows="$(sed -n 's/.* rows=\([0-9]*\).*/\1/p' <<< "$L")"
        st="$(sed -n 's/.* stuck=\([0-9]*\).*/\1/p' <<< "$L")"
        on="$(sed -n 's/.* on=\([0-9]*\/[0-9]*\).*/\1/p' <<< "$L")"
        vis="$(sed -n 's/.* visible=\([a-z_]*\).*/\1/p' <<< "$L")"
        if [ "${rows:-0}" -ge 1 ] && [ "$st" = 0 ] && [ "${on%/*}" = "${on#*/}" ] && [ "$vis" = "${p%%:*}" ]; then
            ok "$p / $step: $rows sor, nem maradt kiemelés (.on: $on)"
        else
            bad "$p / $step: $L"
        fi
    done
done

echo "== 2. valódi kattintás (wlrctl virtuális egér) a Beállítások oldalon"
if command -v wlrctl >/dev/null 2>&1; then
    # ~8 s: kattintás a lap fejlécére (nem navigál: csak az elengedéses törlés futhat),
    # ~10 s: kattintás a Szolgáltatások kategória „Bemondások” sorára (a launcher kiírja a helyét:
    # „PRESS tap target x=… y=…”), majd az egér el a sorokról
    PRE="export PATH=$FB:\$PATH; ( sleep 8; wlrctl pointer move -4000 -4000; wlrctl pointer move 900 90; \
wlrctl pointer click left; sleep 2; \
XY=\$(sed -n 's/^PRESS tap target x=\([0-9]*\) y=\([0-9]*\)\$/\1 \2/p' $T/launcher.log | head -n1); \
wlrctl pointer move -4000 -4000; wlrctl pointer move \${XY:-0 0}; wlrctl pointer click left; sleep 0.5; \
wlrctl pointer move 0 -300 ) >/dev/null 2>&1 &" \
        WAIT=17 bash run-headless.sh 1920x1080 press-tap.png PTH_TEST_PRESS=tap > press-tap.out 2>&1
    rc=$?
    if [ "$rc" -eq 0 ]; then ok "run-headless (tap): nincs kivétel"
    else bad "run-headless (tap) rc=$rc"; tail -n 20 press-tap.out; fi
    R="$(grep -m1 '^PRESS page=settings step=release ' launcher.log || true)"
    if [ -z "$R" ] || [ "$(sed -n 's/.* releases=\([0-9]*\).*/\1/p' <<< "$R")" = 0 ]; then
        echo "  KIHAGYVA: a virtuális egér eseménye nem érkezett meg (${R:-nincs sor}) – labwc / wlrctl?"
    else
        if [ "$(sed -n 's/.* stuck=\([0-9]*\).*/\1/p' <<< "$R")" = 0 ]; then
            ok "elengedés után a bent maradt kiemelés törlődött ($R)"
        else bad "elengedés után kiemelt sor maradt: $R"; fi
        PG="$(sed -n 's/^PRESS tap page=//p' launcher.log | head -n1)"
        if [ "$PG" = bemondasok ]; then ok "a valódi kattintás megnyitotta a Szolgáltatások › Bemondások aloldalt"
        else bad "a kattintás nem a Bemondások oldalt nyitotta meg (${PG:-?})"; fi
        L="$(grep -m1 '^PRESS page=settings step=tap ' launcher.log || true)"
        if [ "$(sed -n 's/.* stuck=\([0-9]*\).*/\1/p' <<< "$L")" = 0 ]; then
            ok "koppintás + visszalépés után nincs kiemelt sor"
        else bad "kiemelt sor maradt: ${L:-nincs eredmény}"; fi
    fi
else
    echo "  KIHAGYVA: nincs wlrctl"
fi

echo
echo "Eredmény: $PASS OK, $FAIL HIBA"
[ "$FAIL" -eq 0 ]
