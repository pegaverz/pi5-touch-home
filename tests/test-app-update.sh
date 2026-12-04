#!/bin/bash
# Homokozó teszt a GitHub frissítéshez (app_update.py + pi5-touch-home-root app-update).
# Root nélkül fut, hamis GitHub API szerverrel és lokális bare git tárolóval.
# Az élő rendszert (/opt/pi5-touch-home, ~/.config/pi5-touch-home) SOHA nem érinti!
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
if [ -f "$HERE/src/pi5-touch-home-root" ]; then
    SRC_ROOT="$HERE/src"
elif [ -f "$HERE/../src/pi5-touch-home-root" ]; then
    SRC_ROOT="$(cd "$HERE/../src" && pwd)"
else
    echo "Nem található a src/ mappa" >&2
    exit 1
fi

T="$(mktemp -d)"
trap 'kill "${API_PID:-}" 2>/dev/null || true; rm -rf "$T"' EXIT

PASS=0
FAIL=0
ok() { PASS=$((PASS + 1)); echo "  OK: $1"; }
bad() { FAIL=$((FAIL + 1)); echo "  HIBA: $1" >&2; }

check() {
    if eval "$1"; then ok "$2"; else bad "$2"; fi
}

# 1. Lokális bare git tároló hamis kiadásokkal (v0.1.0, v0.2.0, hibás v0.3.0, dev ág)
BARE="$T/remote.git"
WORK="$T/work"
git init --bare -q "$BARE"
git init -q "$WORK"
git -C "$WORK" config user.email "test@example.com"
git -C "$WORK" config user.name "Test"

make_config_sh() {
    local ver="$1"
    local fail_mode="${2:-0}"
    cat > "$WORK/config.sh" <<EOF
#!/bin/bash
set -e
APP_OUT="$T/opt"
mkdir -p "\$APP_OUT"
if [ "$fail_mode" = "1" ]; then
    echo "Szimulált config.sh hiba ($ver)" >&2
    exit 1
fi
printf '%s\n' "$ver" > "\$APP_OUT/VERSION"
printf '%s\n' "\$(cd "\$(dirname "\$0")" && pwd)" > "\$APP_OUT/source-dir"
echo "config.sh telepítve: $ver"
EOF
    chmod +x "$WORK/config.sh"
}

# v0.1.0
echo "v0.1.0" > "$WORK/VERSION"
echo "pkg-a" > "$WORK/packages.txt"
make_config_sh "v0.1.0" 0
git -C "$WORK" add -A
git -C "$WORK" commit -q -m "Kezdeti v0.1.0"
git -C "$WORK" branch -M main
git -C "$WORK" tag v0.1.0

# v0.2.0 (packages.txt változatlan -> REBOOT_REQUIRED=0)
echo "v0.2.0" > "$WORK/VERSION"
make_config_sh "v0.2.0" 0
git -C "$WORK" add -A
git -C "$WORK" commit -q -m "Stabil kiadás v0.2.0"
git -C "$WORK" tag v0.2.0

# v0.3.0 (hibás config.sh -> rollback teszt!)
echo "v0.3.0" > "$WORK/VERSION"
echo "pkg-a" > "$WORK/packages.txt"
echo "pkg-b" >> "$WORK/packages.txt"
make_config_sh "v0.3.0" 1
git -C "$WORK" add -A
git -C "$WORK" commit -q -m "Hibás kiadás v0.3.0"
git -C "$WORK" tag v0.3.0

# dev ág v0.2.0-ról indulva (packages.txt megváltozik -> REBOOT_REQUIRED=1)
git -C "$WORK" checkout -q -b dev v0.2.0
echo "v0.2.0" > "$WORK/VERSION"
printf "pkg-a\npkg-new\n" > "$WORK/packages.txt"
make_config_sh "v0.2.0-dev" 0
git -C "$WORK" add -A
git -C "$WORK" commit -q -m "Fejlesztői teszt commit"
DEV_SHA="$(git -C "$WORK" rev-parse --short=7 HEAD)"

git -C "$WORK" remote add origin "$BARE"
git -C "$WORK" push -q origin main dev --tags

# 2. Homokozós felhasználói home (nem-git feltöltött telepítés + megőrzendő beállítások)
FAKE_HOME="$T/home/testuser"
FAKE_OPT="$T/opt"
FAKE_STATE="$T/state"
mkdir -p "$FAKE_HOME/.config/pi5-touch-home" "$FAKE_HOME/.ssh" "$FAKE_HOME/pi5-touch-home" "$FAKE_OPT" "$FAKE_STATE"

# Felhasználói beállítások és kulcsok, amelyeknek érintetlenül meg kell maradniuk
echo '{"setup_done": true, "custom_marker": "KEEP_ME"}' > "$FAKE_HOME/.config/pi5-touch-home/settings.json"
echo '{"token": "secret-keep"}' > "$FAKE_HOME/.config/pi5-touch-home/speaker.json"
echo 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey user@host' > "$FAKE_HOME/.ssh/authorized_keys"

# Nem-git (feltöltött) forrásmappa v0.1.0 állapotban
echo "v0.1.0" > "$FAKE_HOME/pi5-touch-home/VERSION"
echo "pkg-a" > "$FAKE_HOME/pi5-touch-home/packages.txt"
cat > "$FAKE_HOME/pi5-touch-home/config.sh" <<EOF
#!/bin/bash
printf 'v0.1.0\n' > "$FAKE_OPT/VERSION"
printf '%s\n' "$FAKE_HOME/pi5-touch-home" > "$FAKE_OPT/source-dir"
EOF
chmod +x "$FAKE_HOME/pi5-touch-home/config.sh"
bash "$FAKE_HOME/pi5-touch-home/config.sh"

# Homokozós pi5-touch-home-root másolat
ROOT_COPY="$T/pi5-touch-home-root"
cp "$SRC_ROOT/pi5-touch-home-root" "$ROOT_COPY"
sed -i \
    -e "s|^STATE=.*|STATE=$FAKE_STATE|" \
    -e "s|^APP_DIR=.*|APP_DIR=$FAKE_OPT|" \
    -e "s|^APP_REPO_URL=.*|APP_REPO_URL=$BARE|" \
    -e "s|^APP_BACKUPS=.*|APP_BACKUPS=$FAKE_STATE/backups|" \
    -e "s|^APP_HOME_OVERRIDE=.*|APP_HOME_OVERRIDE=$FAKE_HOME|" \
    "$ROOT_COPY"
chmod +x "$ROOT_COPY"

echo "== 1. app_update.py: hamis GitHub API teszt (stabil + dev + 404) =="
python3 - "$SRC_ROOT" "$FAKE_OPT/VERSION" "$T/app-update.json" "$DEV_SHA" <<'PY'
import http.server, json, os, socketserver, sys, threading
src_root, ver_file, cache_file, dev_sha = sys.argv[1:5]
sys.path.insert(0, src_root)
import app_update

mode = {"release_404": False}

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path == "/repos/pegaverz/pi5-touch-home/releases/latest":
            if mode["release_404"]:
                self.send_response(404); self.end_headers(); return
            body = json.dumps({
                "tag_name": "v0.2.0",
                "published_at": "2026-12-03T18:00:00Z",
                "body": "- Új funkció\n- Hibajavítás",
            }).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(body)
        elif self.path == "/repos/pegaverz/pi5-touch-home/commits/v0.2.0":
            body = json.dumps({"sha": "abcdef0" + "0" * 33}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(body)
        elif self.path == "/repos/pegaverz/pi5-touch-home/commits/dev":
            body = json.dumps({
                "sha": dev_sha + "0" * 33,
                "commit": {
                    "message": "Fejlesztői teszt commit",
                    "committer": {"date": "2026-12-03T18:10:00Z"},
                },
            }).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404); self.end_headers()

srv = socketserver.TCPServer(("127.0.0.1", 0), Handler)
port = srv.server_address[1]
t = threading.Thread(target=srv.serve_forever, daemon=True)
t.start()
api = f"http://127.0.0.1:{port}"

r1 = app_update.check_github(dev_channel=False, api_base=api, version_path=ver_file, cache_path=cache_file)
assert r1["available"] is True and r1["latest_version"] == "v0.2.0" and "Új funkció" in r1["notes"], r1
print("  OK: stabil frissítés észlelve (v0.1.0 -> v0.2.0 + kiadási jegyzet)")

# Ha már v0.2.0 van telepítve -> naprakész
open(ver_file, "w").write("v0.2.0\n")
r2 = app_update.check_github(dev_channel=False, api_base=api, version_path=ver_file, cache_path=cache_file)
assert r2["available"] is False and r2["status"] == "up_to_date", r2
print("  OK: naprakész állapot felismerve (v0.2.0)")

# Azonos verzió, de dev commit van telepítve -> stabil visszaállítás felajánlva
open(ver_file, "w").write("v0.2.0 2222222 2026-12-02\n")
r2b = app_update.check_github(dev_channel=False, api_base=api, version_path=ver_file, cache_path=cache_file)
assert r2b["available"] is True and r2b.get("reinstall") and r2b["latest_commit"] == "abcdef0", r2b
open(ver_file, "w").write("v0.2.0 abcdef0 2026-12-02\n")
r2c = app_update.check_github(dev_channel=False, api_base=api, version_path=ver_file, cache_path=cache_file)
assert r2c["available"] is False and not r2c.get("reinstall"), r2c
print("  OK: dev -> stabil visszaállítás felajánlva azonos verziónál (és csak eltérő commitnál)")

# Prerelease számérték szerint: rc2 < rc10
assert app_update.is_newer_version("v0.2.0-rc10", "v0.2.0-rc2")
assert not app_update.is_newer_version("v0.2.0-rc2", "v0.2.0-rc10")
assert app_update.is_newer_version("v0.2.0", "v0.2.0-rc10")
assert app_update.is_newer_version("v0.2.0-beta", "v0.2.0-alpha.3")
assert not app_update.is_newer_version("v0.2.0-rc1", "v0.2.0-rc1")
print("  OK: prerelease összehasonlítás számértékkel (rc2 < rc10)")

# 404 (még nincs kiadás)
mode["release_404"] = True
r3 = app_update.check_github(dev_channel=False, api_base=api, version_path=ver_file, cache_path=cache_file)
assert r3["available"] is False and r3["status"] == "no_release", r3
print("  OK: 404 (nincs még kiadás) tisztán kezelve")

# Dev csatorna
open(ver_file, "w").write("v0.1.0 1111111 2026-12-01\n")
r4 = app_update.check_github(dev_channel=True, api_base=api, version_path=ver_file, cache_path=cache_file)
assert r4["available"] is True and r4["latest_commit"] == dev_sha and r4["latest_date"], r4
print(f"  OK: dev csatorna észlelve (commit {dev_sha}, dátum {r4['latest_date']})")

# Vissza v0.1.0-ra a shell teszthez
open(ver_file, "w").write("v0.1.0\n")
srv.shutdown()
PY
[ $? -eq 0 ] && PASS=$((PASS + 6)) || FAIL=$((FAIL + 1))

echo "== 2. pi5-touch-home-root app-update: paraméter-ellenőrzés =="
"$ROOT_COPY" app-update badchan v0.2.0 testuser >/dev/null 2>&1; rc=$?
check "[ $rc -eq 64 ]" "rossz csatorna elutasítva (64)"

"$ROOT_COPY" app-update stable 'v0.2.0;id' testuser >/dev/null 2>&1; rc=$?
check "[ $rc -eq 64 ]" "parancsinjektálás a tagben elutasítva (64)"

"$ROOT_COPY" app-update dev '../etc/passwd' testuser >/dev/null 2>&1; rc=$?
check "[ $rc -eq 64 ]" "rossz dev ref elutasítva (64)"

"$ROOT_COPY" app-update stable v0.2.0 'root;id' >/dev/null 2>&1; rc=$?
check "[ $rc -eq 64 ]" "rossz felhasználó elutasítva (64)"

echo "== 3. Átállás nem-git mappáról + stabil frissítés v0.1.0 -> v0.2.0 =="
OUT="$("$ROOT_COPY" app-update stable v0.2.0 testuser 2>&1)"; rc=$?
check "[ $rc -eq 0 ]" "v0.2.0 frissítés sikeres (rc=0)"
check "[ -d '$FAKE_HOME/pi5-touch-home/.git' ]" "nem-git mappa átállt git klónra"
check "grep -qx 'v0.2.0' '$FAKE_OPT/VERSION'" "VERSION frissült v0.2.0-ra"
check "echo \"\$OUT\" | grep -qx 'REBOOT_REQUIRED=0'" "változatlan packages.txt -> REBOOT_REQUIRED=0"
check "grep -q 'KEEP_ME' '$FAKE_HOME/.config/pi5-touch-home/settings.json'" "settings.json érintetlenül megmaradt"
check "grep -q 'secret-keep' '$FAKE_HOME/.config/pi5-touch-home/speaker.json'" "speaker.json érintetlenül megmaradt"
check "grep -q 'ITestKey' '$FAKE_HOME/.ssh/authorized_keys'" "authorized_keys érintetlenül megmaradt"

echo "== 4. Hibás config.sh (v0.3.0) -> automatikus rollback v0.2.0-ra =="
OUT_FAIL="$("$ROOT_COPY" app-update stable v0.3.0 testuser 2>&1)"; rc=$?
check "[ $rc -ne 0 ]" "hibás v0.3.0 nem 0 kóddal tért vissza"
check "grep -qx 'v0.2.0' '$FAKE_OPT/VERSION'" "rollback visszaállította a v0.2.0-t"
check "grep -qx 'v0.2.0' '$FAKE_HOME/pi5-touch-home/VERSION'" "forrásmappa is visszaállt v0.2.0-ra"
check "echo \"\$OUT_FAIL\" | grep -q 'visszaállít'" "magyar visszaállítási üzenet megjelent"

echo "== 5. Fejlesztői (dev) ág frissítése ($DEV_SHA, packages.txt változás -> REBOOT_REQUIRED=1) =="
OUT_DEV="$("$ROOT_COPY" app-update dev "$DEV_SHA" testuser 2>&1)"; rc=$?
check "[ $rc -eq 0 ]" "dev frissítés sikeres (rc=0)"
check "grep -qx 'v0.2.0-dev' '$FAKE_OPT/VERSION'" "dev változat települt"
check "echo \"\$OUT_DEV\" | grep -qx 'REBOOT_REQUIRED=1'" "packages.txt változás -> REBOOT_REQUIRED=1"

echo
echo "Eredmény: $PASS OK, $FAIL HIBA"
[ "$FAIL" -eq 0 ]
