#!/bin/bash
# Statikus ellenőrzés + Pi nélküli unittest egyetlen futtatóval (PC-n, bármilyen Linuxon,
# Windowson Git Bash-ből; a Pi homokozójában is):
#   bash tests/run-static.sh            # minden lépés (hiányzó eszköz = KIHAGYVA)
#   STRICT=1 bash tests/run-static.sh   # hiányzó eszköz = HIBA (CI mód)
# Lépések:
#   1. bash -n minden shell szkriptre
#   2. shellcheck (.shellcheckrc: csak SC1091 globális; minden más soronként indokolva)
#   3. py_compile minden Python fájlra (src/, scripts/, tests/)
#   4. ruff (pyproject.toml: E, F, W, B, S; lenyelt S110/S112 külön mérve)
#   5. subprocess timeout ellenőrzés (AST: run/call/check_output/check_call timeout nélkül)
#   6. bandit (pyproject.toml: Medium/High kapu, Low összegzés infóként)
#   7. vulture (pyproject.toml: halott kód ellenőrzés)
#   8. gitleaks (.gitleaks.toml: titkok ellenőrzése a teljes git-történetben)
#   9. python3 -m unittest discover -s tests/unit
# Kilépési kód: 0 = minden kötelező lépés rendben, 1 = volt hiba.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
if [ -d "$HERE/../src" ] && [ -f "$HERE/../config.sh" ]; then R="$(cd "$HERE/.." && pwd)"; T="$R/tests"
else R="$HERE"; T="$HERE"; fi                        # homokozó: a szkriptek egy mappában
cd "$R" || exit 1
PASS=0; FAIL=0; SKIP=0
ok()   { PASS=$((PASS + 1)); echo "  OK: $1"; }
bad()  { FAIL=$((FAIL + 1)); echo "  HIBA: $1"; }
skip() { SKIP=$((SKIP + 1)); echo "  KIHAGYVA: $1"; }

# Homokozó / felhasználói eszközútvonalak felvétele (Pi tools/bin, ~/.local/bin, Windows user Scripts)
_add_path() {
    local d="$1"
    if command -v cygpath >/dev/null 2>&1; then d="$(cygpath -u "$d" 2>/dev/null || echo "$d")"; fi
    [ -d "$d" ] && PATH="$PATH:$d"
}
for _d in "$HERE/tools/bin" "$R/tools/bin" "$HOME/.local/bin"; do
    _add_path "$_d"
done
if [ -n "${LOCALAPPDATA:-}" ]; then
    _add_path "$LOCALAPPDATA/Programs/gitleaks"
fi
if [ -n "${APPDATA:-}" ]; then
    _ad_u="$APPDATA"
    if command -v cygpath >/dev/null 2>&1; then _ad_u="$(cygpath -u "$_ad_u" 2>/dev/null || echo "$_ad_u")"; fi
    for _d in "$_ad_u"/Python/Python*/Scripts; do
        [ -d "$_d" ] && PATH="$PATH:$_d"
    done
fi
export PATH

PY=""
for c in "${PYTHON:-}" python3 python; do
    [ -n "$c" ] && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1 && { PY="$c"; break; }
done
if [ -z "$PY" ]; then
    for c in "${PYTHON:-}" python3 python; do
        [ -n "$c" ] && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 8))' >/dev/null 2>&1 && { PY="$c"; break; }
    done
fi
[ -n "$PY" ] || { echo "nincs használható python3" >&2; exit 2; }

find_tool() {
    local override="$1" name="$2"
    if [ -n "$override" ] && command -v "$override" >/dev/null 2>&1; then
        echo "$override"; return 0
    fi
    if command -v "$name" >/dev/null 2>&1; then
        echo "$name"; return 0
    fi
    return 1
}

SH_FILES=()
for f in setup.sh config.sh android.sh \
         src/pi5-touch-home-root src/pi5-touch-home-check \
         src/pi5-touch-home-events src/pi5-touch-home-uninstall src/pi5-touch-home-measure \
         src/*.sh scripts/*.sh git-hooks/* "$T"/*.sh; do
    [ -f "$f" ] && SH_FILES+=("$f")
done

PY_FILES=()
for f in src/*.py scripts/*.py "$T"/*.py "$T"/unit/*.py; do
    [ -f "$f" ] && PY_FILES+=("$f")
done

echo "== 1. bash -n (${#SH_FILES[@]} szkript)"
n_ok=0
for f in "${SH_FILES[@]}"; do
    if out="$(bash -n "$f" 2>&1)"; then n_ok=$((n_ok + 1)); else bad "bash -n $f: $out"; fi
done
[ "$n_ok" -eq "${#SH_FILES[@]}" ] && ok "bash -n: mind a ${#SH_FILES[@]} szkript szintaktikailag helyes"

echo "== 2. shellcheck"
if SC_BIN="$(find_tool "${SHELLCHECK:-}" shellcheck)"; then
    if out="$("$SC_BIN" -f gcc "${SH_FILES[@]}" 2>&1)"; then
        ok "shellcheck ($("$SC_BIN" --version | sed -n 's/^version: //p')): nincs jelzés"
    else
        bad "shellcheck jelzések:"; printf '%s\n' "$out" | sed 's/^/      /'
    fi
elif [ "${STRICT:-0}" = 1 ]; then
    bad "nincs shellcheck (STRICT=1)"
else
    skip "nincs shellcheck (apt install shellcheck / pip install shellcheck-py)"
fi

echo "== 3. py_compile"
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

echo "== 4. ruff (Python lint)"
RUFF_TARGETS=()
for d in src scripts tests unit; do
    [ -d "$d" ] && [ "$d" != "unit" ] && RUFF_TARGETS+=("$d")
done
[ ! -d "tests" ] && [ -d "unit" ] && RUFF_TARGETS+=("unit")
for f in "$T"/*.py; do
    [ -f "$f" ] && [ "$T" = "$R" ] && RUFF_TARGETS+=("$f")
done
if RUFF_BIN="$(find_tool "${RUFF:-}" ruff)"; then
    if out="$("$RUFF_BIN" check --ignore S110,S112 "${RUFF_TARGETS[@]}" 2>&1)"; then
        s110_cnt="$("$RUFF_BIN" check --select S110,S112 "${RUFF_TARGETS[@]}" --output-format concise 2>/dev/null | grep -cE '^.+:[0-9]+:[0-9]+:' || true)"
        ok "ruff ($("$RUFF_BIN" --version | awk '{print $2}')): kötelező szabályok rendben (nyitott S110/S112: $s110_cnt)"
    else
        bad "ruff jelzések:"; printf '%s\n' "$out" | sed 's/^/      /'
    fi
elif [ "${STRICT:-0}" = 1 ]; then
    bad "nincs ruff (STRICT=1)"
else
    skip "nincs ruff (pip install ruff)"
fi

echo "== 5. subprocess timeout ellenőrzés"
if out="$("$PY" - src scripts <<'PYEOF' 2>&1
import ast, glob, os, sys
missing = []
for base in sys.argv[1:]:
    if not os.path.isdir(base):
        continue
    for p in sorted(glob.glob(os.path.join(base, "*.py"))):
        with open(p, encoding="utf-8") as f:
            src = f.read()
        lines = src.splitlines()
        tree = ast.parse(src, p)
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
                if (isinstance(n.func.value, ast.Name) and n.func.value.id == "subprocess"
                        and n.func.attr in ("run", "check_output", "check_call", "call")):
                    if "timeout" not in {k.arg for k in n.keywords}:
                        ln = lines[n.lineno - 1] if 0 < n.lineno <= len(lines) else ""
                        if "noqa: PTH-TIMEOUT" not in ln:
                            missing.append(f"{p}:{n.lineno}: subprocess.{n.func.attr} timeout nélkül")
print("\n".join(missing))
sys.exit(1 if missing else 0)
PYEOF
)"; then
    ok "subprocess timeout: minden src/ és scripts/ hívás védett"
else
    bad "subprocess timeout hiányzik:"; printf '%s\n' "$out" | sed 's/^/      /'
fi

echo "== 6. bandit (Python biztonság)"
BANDIT_DIRS=()
for d in src scripts; do [ -d "$d" ] && BANDIT_DIRS+=("$d"); done
if BANDIT_BIN="$(find_tool "${BANDIT:-}" bandit)"; then
    if out="$("$BANDIT_BIN" -c pyproject.toml -r "${BANDIT_DIRS[@]}" -ll -q 2>&1)"; then
        ok "bandit: nincs Medium/High találat"
    else
        bad "bandit Medium/High jelzések:"; printf '%s\n' "$out" | sed 's/^/      /'
    fi
elif [ "${STRICT:-0}" = 1 ]; then
    bad "nincs bandit (STRICT=1)"
else
    skip "nincs bandit (pip install bandit)"
fi

echo "== 7. vulture (halott kód)"
if VULTURE_BIN="$(find_tool "${VULTURE:-}" vulture)"; then
    if out="$("$VULTURE_BIN" --config pyproject.toml 2>&1)"; then
        ok "vulture: nincs magabiztos halott kód (>=80%)"
    else
        bad "vulture jelzések:"; printf '%s\n' "$out" | sed 's/^/      /'
    fi
elif [ "${STRICT:-0}" = 1 ]; then
    bad "nincs vulture (STRICT=1)"
else
    skip "nincs vulture (pip install vulture)"
fi

echo "== 8. gitleaks (titkok a git-történetben)"
if [ ! -d "$R/.git" ]; then
    skip "gitleaks: nincs .git könyvtár (homokozó)"
elif GL_BIN="$(find_tool "${GITLEAKS:-}" gitleaks)"; then
    if out="$("$GL_BIN" git --no-banner --redact --config .gitleaks.toml 2>&1)"; then
        ok "gitleaks ($("$GL_BIN" version 2>/dev/null | head -n 1)): nincs szivárgó titok"
    else
        bad "gitleaks jelzés:"; printf '%s\n' "$out" | sed 's/^/      /'
    fi
elif [ "${STRICT:-0}" = 1 ]; then
    bad "nincs gitleaks (STRICT=1)"
else
    skip "nincs gitleaks (github.com/gitleaks/gitleaks)"
fi

echo "== 9. unittest (tests/unit)"
if [ "${SKIP_UNIT:-0}" = 1 ]; then
    skip "unittest kihagyva (SKIP_UNIT=1)"
elif [ -d "$T/unit" ]; then
    _EV_TMP="$(mktemp -d "${TMPDIR:-/tmp}/pth-unit-ev.XXXXXX")"
    out="$(PYTHONDONTWRITEBYTECODE=1 PTH_EVENTS_LOG="$_EV_TMP/events.log" "$PY" -m unittest discover -s "$T/unit" 2>&1)"; rc=$?
    rm -rf "$_EV_TMP"
    summary="$(printf '%s\n' "$out" | grep -E '^(Ran [0-9]+ tests|OK|FAILED)' | tr '\n' ' ')"
    if [ "$rc" -eq 0 ]; then ok "unittest: $summary"
    else bad "unittest: $summary"; printf '%s\n' "$out" | grep -vE '^\.*$' | tail -n 40 | sed 's/^/      /'; fi
else
    bad "hiányzik: $T/unit"
fi

echo
echo "Eredmény: $PASS OK, $FAIL HIBA, $SKIP kihagyva"
[ "$FAIL" -eq 0 ]
