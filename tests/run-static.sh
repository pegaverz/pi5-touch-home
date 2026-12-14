#!/bin/bash
# Statikus ellenőrzés + Pi nélküli unittest egyetlen futtatóval (PC-n, bármilyen Linuxon,
# Windowson Git Bash-ből; a Pi homokozójában is):
#   bash tests/run-static.sh            # minden lépés
#   STRICT=1 bash tests/run-static.sh   # hiányzó shellcheck = hiba (kihagyás helyett)
# Lépések:
#   1. bash -n minden shell szkriptre
#   2. shellcheck (ha van: apt install shellcheck, vagy pip install shellcheck-py).
#      Egyetlen globális kivétel: SC1091 („nem követi a source-olt fájlt”) – a tesztek
#      futás közben generált fájlokat töltenek be, ezeket a shellcheck nem láthatja.
#      Minden más szándékos mintát a sor előtt, indoklással kapcsolunk ki.
#   3. py_compile minden Python fájlra (src/, scripts/, tests/)
#   4. python3 -m unittest discover -s tests/unit (settings, speaker, .pub, sun_events,
#      gyorsbillentyű-XML, root segéd bemenetei, config.sh sablonok)
# Kilépési kód: 0 = minden rendben, 1 = volt hiba. Utolsó sor: „Eredmény: N OK, M HIBA, K kihagyva”.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
if [ -d "$HERE/../src" ] && [ -f "$HERE/../config.sh" ]; then R="$(cd "$HERE/.." && pwd)"; T="$R/tests"
else R="$HERE"; T="$HERE"; fi                        # homokozó: a szkriptek egy mappában
cd "$R" || exit 1
PASS=0; FAIL=0; SKIP=0
ok() { PASS=$((PASS + 1)); echo "  OK: $1"; }
bad() { FAIL=$((FAIL + 1)); echo "  HIBA: $1"; }
skip() { SKIP=$((SKIP + 1)); echo "  KIHAGYVA: $1"; }

PY=""
for c in "${PYTHON:-}" python3 python; do
    [ -n "$c" ] && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 8))' >/dev/null 2>&1 && { PY="$c"; break; }
done
[ -n "$PY" ] || { echo "nincs használható python3" >&2; exit 2; }

SH_FILES=()
for f in setup.sh config.sh android.sh src/pi5-touch-home-root src/pi5-touch-home-check \
         src/pi5-touch-home-events src/pi5-touch-home-uninstall src/pi5-touch-home-measure \
         scripts/*.sh git-hooks/* "$T"/*.sh; do
    [ -f "$f" ] && SH_FILES+=("$f")
done

echo "== 1. bash -n (${#SH_FILES[@]} szkript)"
n_ok=0
for f in "${SH_FILES[@]}"; do
    if out="$(bash -n "$f" 2>&1)"; then n_ok=$((n_ok + 1)); else bad "bash -n $f: $out"; fi
done
[ "$n_ok" -eq "${#SH_FILES[@]}" ] && ok "bash -n: mind a ${#SH_FILES[@]} szkript szintaktikailag helyes"

echo "== 2. shellcheck"
SC="${SHELLCHECK:-shellcheck}"
if command -v "$SC" >/dev/null 2>&1; then
    if out="$("$SC" -f gcc -e SC1091 "${SH_FILES[@]}" 2>&1)"; then
        ok "shellcheck ($("$SC" --version | sed -n 's/^version: //p')): nincs jelzés"
    else
        bad "shellcheck jelzések:"; printf '%s\n' "$out" | sed 's/^/      /'
    fi
elif [ "${STRICT:-0}" = 1 ]; then
    bad "nincs shellcheck (STRICT=1)"
else
    skip "nincs shellcheck (apt install shellcheck / pip install shellcheck-py)"
fi

echo "== 3. py_compile"
PY_FILES=()
for f in src/*.py scripts/*.py "$T"/*.py "$T"/unit/*.py; do
    [ -f "$f" ] && PY_FILES+=("$f")
done
if out="$("$PY" - "${PY_FILES[@]}" <<'PYEOF' 2>&1
import os, py_compile, sys, tempfile
bad = []
with tempfile.TemporaryDirectory() as d:          # nem marad __pycache__ a tárolóban
    for i, f in enumerate(dict.fromkeys(sys.argv[1:])):
        try:
            py_compile.compile(f, cfile=os.path.join(d, f"{i}.pyc"), doraise=True)
        except py_compile.PyCompileError as e:
            bad.append(str(e))
print("\n".join(bad))
sys.exit(1 if bad else 0)
PYEOF
)"; then
    ok "py_compile: ${#PY_FILES[@]} Python fájl"
else
    bad "py_compile:"; printf '%s\n' "$out" | sed 's/^/      /'
fi

echo "== 4. unittest (tests/unit)"
if [ -d "$T/unit" ]; then
    out="$(PYTHONDONTWRITEBYTECODE=1 "$PY" -m unittest discover -s "$T/unit" 2>&1)"; rc=$?
    summary="$(printf '%s\n' "$out" | grep -E '^(Ran [0-9]+ tests|OK|FAILED)' | tr '\n' ' ')"
    if [ "$rc" -eq 0 ]; then ok "unittest: $summary"
    else bad "unittest: $summary"; printf '%s\n' "$out" | grep -vE '^\.*$' | tail -n 40 | sed 's/^/      /'; fi
else
    bad "hiányzik: $T/unit"
fi

echo
echo "Eredmény: $PASS OK, $FAIL HIBA, $SKIP kihagyva"
[ "$FAIL" -eq 0 ]
