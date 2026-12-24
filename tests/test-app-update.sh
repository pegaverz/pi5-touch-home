#!/bin/bash
# Homokozó teszt a GitHub frissítéshez (app_update.py + pi5-touch-home-root app-update).
# Root nélkül fut, hamis GitHub API szerverrel és lokális bare git tárolóval.
# Az élő rendszert (/opt/pi5-touch-home, ~/.config/pi5-touch-home) SOHA nem érinti!
#
# Átállási teszt: a jelenleg a Pi-n futó (régi) frissítő telepíti az újat, az új pedig a
# saját root tárolójából (homokozóban: $T/state/repo) frissít tovább, hibánál rollback-kel.
# A régi frissítő: old/pi5-touch-home-root (a tests/upload.sh tölti fel), vagy git-ből.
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
trap 'kill "${API_PID:-}" 2>/dev/null || true; [ -f "$T/daemons" ] && kill $(cat "$T/daemons") 2>/dev/null; chmod -R u+rwX "$T" 2>/dev/null; rm -rf "$T"' EXIT

PASS=0
FAIL=0
ok() { PASS=$((PASS + 1)); echo "  OK: $1"; }
bad() { FAIL=$((FAIL + 1)); echo "  HIBA: $1" >&2; }

check() {
    if eval "$1"; then ok "$2"; else bad "$2"; fi
}

# A régi (most élesben futó) frissítő
OLD_REF="${OLD_REF:-8719de4}"
OLD_ROOT="$T/old-root"
if [ -f "$HERE/old/pi5-touch-home-root" ]; then
    cp "$HERE/old/pi5-touch-home-root" "$OLD_ROOT"
elif git -C "$SRC_ROOT/.." show "$OLD_REF:src/pi5-touch-home-root" > "$OLD_ROOT" 2>/dev/null; then
    :
else
    rm -f "$OLD_ROOT"
fi

FAKE_HOME="$T/home/testuser"
FAKE_OPT="$T/opt"
FAKE_STATE="$T/state"
REPO="$FAKE_STATE/repo"
USRC="$FAKE_HOME/pi5-touch-home"
mkdir -p "$FAKE_HOME/.config/pi5-touch-home" "$FAKE_HOME/.ssh" "$FAKE_OPT" "$FAKE_STATE"

# Homokozós root segéd: útvonalak a tesztmappába, helyi (file) git engedélyezve,
# cél OS: hamis Raspberry Pi OS Lite (Debian 13 trixie, arm64) – Ubuntu CI-n is fut.
FAKE_OS_TRIXIE="$T/os-release-trixie"
cat > "$FAKE_OS_TRIXIE" <<'EOF'
PRETTY_NAME="Debian GNU/Linux 13 (trixie)"
NAME="Debian GNU/Linux"
VERSION_ID="13"
VERSION="13 (trixie)"
VERSION_CODENAME=trixie
ID=debian
EOF
cat > "$T/patch-root.sh" <<EOF
#!/bin/bash
sed -e "s|^STATE=.*|STATE=$FAKE_STATE|" \\
    -e "s|^APP_DIR=.*|APP_DIR=$FAKE_OPT|" \\
    -e "s|^APP_REPO_URL=.*|APP_REPO_URL=\${3:-$T/remote.git}|" \\
    -e "s|^APP_BACKUPS=.*|APP_BACKUPS=$FAKE_STATE/backups|" \\
    -e "s|^APP_HOME_OVERRIDE=.*|APP_HOME_OVERRIDE=$FAKE_HOME|" \\
    -e "s|^APP_GIT_FILE_PROTO=.*|APP_GIT_FILE_PROTO=always|" \\
    -e "s|^APP_LOCK_FILE=.*|APP_LOCK_FILE=$FAKE_STATE/update.lock|" \\
    -e "s|^OS_RELEASE_FILE=.*|OS_RELEASE_FILE=\${4:-$FAKE_OS_TRIXIE}|" \\
    -e "s|^ARCH_OVERRIDE=.*|ARCH_OVERRIDE=aarch64|" \\
    "\$1" > "\$2.new" && chmod 755 "\$2.new" && mv -f "\$2.new" "\$2"
EOF
chmod +x "$T/patch-root.sh"

# 1. Lokális bare git tároló hamis kiadásokkal
BARE="$T/remote.git"
WORK="$T/work"
git init --bare -q "$BARE"
git init -q "$WORK"
git -C "$WORK" config user.email "test@example.com"
git -C "$WORK" config user.name "Test"

# Hamis config.sh: a saját mappájából telepíti a root segédet a homokozós /opt-ba,
# és VERSION-t ír ("verzió commit dátum"), mint a valódi.
make_config_sh() {
    local ver="$1" fail_mode="${2:-0}"
    cat > "$WORK/config.sh" <<EOF
#!/bin/bash
set -e
HERE_SRC="\$(cd "\$(dirname "\$0")" && pwd)"
mkdir -p "$FAKE_OPT"
if [ -f "\$HERE_SRC/src/pi5-touch-home-root" ]; then
    bash "$T/patch-root.sh" "\$HERE_SRC/src/pi5-touch-home-root" "$FAKE_OPT/pi5-touch-home-root"
fi
cp "\$HERE_SRC/packages.txt" "$FAKE_OPT/packages.txt"
if [ "$fail_mode" = "1" ]; then
    : > "$FAKE_OPT/only-in-$ver"
    echo "Szimulált config.sh hiba ($ver)" >&2
    exit 1
fi
if [ "$fail_mode" = "slow" ]; then
    # Lassú config.sh: a /opt már félig új, a teszt itt szakítja meg (TERM / KILL)
    : > "$FAKE_OPT/only-in-$ver"
    echo \$\$ > "$T/cfg.pid"
    : > "$T/CFG_RUNNING"
    sleep 30
fi
if [ "$fail_mode" = "autostart" ]; then
    # A labwc autostart változik -> újraindítás kell (REBOOT_REQUIRED=1)
    mkdir -p "$FAKE_OPT/labwc"
    echo "autostart $ver" > "$FAKE_OPT/labwc/autostart"
fi
if [ "$fail_mode" = "daemon" ]; then
    # Háttérben maradó „démon”: nem örökölheti a frissítési zárat
    sleep 300 >/dev/null 2>&1 &
    echo \$! >> "$T/daemons"
fi
C="\$(git -c safe.directory='*' -C "\$HERE_SRC" rev-parse --short=7 HEAD 2>/dev/null || true)"
printf '%s %s 2026-12-04\n' "$ver" "\$C" > "$FAKE_OPT/VERSION"
printf '%s\n' "\$HERE_SRC" > "$FAKE_OPT/source-dir"
echo "config.sh telepítve: $ver"
EOF
    chmod +x "$WORK/config.sh"
}
commit_all() { git -C "$WORK" add -A; git -C "$WORK" commit -q -m "$1"; }

mkdir -p "$WORK/src"
# A (v0.1.0): a most élesben futó régi frissítő
if [ -f "$OLD_ROOT" ]; then cp "$OLD_ROOT" "$WORK/src/pi5-touch-home-root"; else cp "$SRC_ROOT/pi5-touch-home-root" "$WORK/src/pi5-touch-home-root"; fi
echo "pkg-a" > "$WORK/packages.txt"
printf 'debian-trixie-arm64\n' > "$WORK/PLATFORM"
make_config_sh "v0.1.0" 0
commit_all "Kezdeti v0.1.0 (régi frissítő)"
git -C "$WORK" branch -M main
git -C "$WORK" tag v0.1.0

# B (v0.2.0): az új frissítő Pi OS jelölővel (PLATFORM)
cp "$SRC_ROOT/pi5-touch-home-root" "$WORK/src/pi5-touch-home-root"
printf 'debian-trixie-arm64\n' > "$WORK/PLATFORM"
make_config_sh "v0.2.0" 0
commit_all "Stabil kiadás v0.2.0 (új frissítő, Pi OS)"
git -C "$WORK" tag v0.2.0
B_SHA="$(git -C "$WORK" rev-parse HEAD)"

# Régi/jelölő nélküli kiadás a main ágon (v0.2.1-noplatform: Pi OS frissítőnek el kell utasítania)
rm -f "$WORK/PLATFORM"
make_config_sh "v0.2.1-noplatform" 0
commit_all "Jelölő nélküli kiadás"
git -C "$WORK" tag v0.2.1-noplatform
printf 'debian-trixie-arm64\n' > "$WORK/PLATFORM"

# D (v0.3.0): hibás config.sh -> rollback
echo "pkg-b" >> "$WORK/packages.txt"
make_config_sh "v0.3.0" 1
commit_all "Hibás kiadás v0.3.0"
git -C "$WORK" tag v0.3.0

# pios ág helyett dev ág (v0.5.0-tól a fejlesztői csatorna újra a dev ágat figyeli)
git -C "$WORK" checkout -q -b dev v0.2.0
printf "pkg-a\npkg-new\n" > "$WORK/packages.txt"
make_config_sh "v0.2.0-dev" 0
commit_all "Fejlesztői teszt commit"
DEV_SHA="$(git -C "$WORK" rev-parse --short=7 HEAD)"
C_FULL="$(git -C "$WORK" rev-parse HEAD)"
make_config_sh "v0.2.0-dev2" daemon
commit_all "Fejlesztői teszt commit 2"
E_FULL="$(git -C "$WORK" rev-parse HEAD)"

# Lassú változat külön ágon (megszakítás / félbemaradt frissítés teszthez)
git -C "$WORK" checkout -q -b slow v0.2.0
make_config_sh "v0.2.0-slow" slow
commit_all "Lassú config.sh"
SLOW_SHA="$(git -C "$WORK" rev-parse HEAD)"
# Hibás root segéd (szintaxishiba) külön ágon: a config.sh lefut, de az ellenőrzés elbukik
git -C "$WORK" checkout -q -b broken v0.2.0
printf '
if then (
' >> "$WORK/src/pi5-touch-home-root"
make_config_sh "v0.2.0-broken" 0
commit_all "Hibás root segéd"
BROKEN_SHA="$(git -C "$WORK" rev-parse HEAD)"
git -C "$WORK" checkout -q -b autostart v0.2.0
make_config_sh "v0.2.0-autostart" autostart
commit_all "Új autostart"
AUTO_SHA="$(git -C "$WORK" rev-parse HEAD)"
git -C "$WORK" checkout -q dev
git -C "$WORK" tag v0.2.9-devonly

git -C "$WORK" remote add origin "$BARE"
git -C "$WORK" push -q origin main dev slow broken autostart --tags
git -C "$BARE" symbolic-ref HEAD refs/heads/main

# 2. Felhasználói beállítások és kulcsok, amelyeknek érintetlenül meg kell maradniuk
echo '{"setup_done": true, "custom_marker": "KEEP_ME"}' > "$FAKE_HOME/.config/pi5-touch-home/settings.json"
echo '{"token": "secret-keep"}' > "$FAKE_HOME/.config/pi5-touch-home/speaker.json"
echo 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey user@host' > "$FAKE_HOME/.ssh/authorized_keys"

echo "v0.1.0" > "$FAKE_OPT/VERSION"

echo "== 1. app_update.py: hamis GitHub API teszt (stabil + dev + PLATFORM + 404) =="
python3 - "$SRC_ROOT" "$FAKE_OPT/VERSION" "$T/app-update.json" "$DEV_SHA" <<'PY'
import base64, http.server, json, os, socketserver, sys, threading
src_root, ver_file, cache_file, dev_sha = sys.argv[1:5]
os.environ["PTH_GITHUB_ETAG_FILE"] = os.path.join(os.path.dirname(cache_file), "github-etag.json")
os.environ["PTH_APP_INSTALLED"] = os.path.join(os.path.dirname(cache_file), "app-installed-none")
os.environ["PTH_APP_INSTALLED_FILE"] = os.environ["PTH_APP_INSTALLED"]
sys.path.insert(0, src_root)
import app_update

mode = {"release_404": False, "huge": False, "no_platform": False, "compare": "ahead", "hits200": 0, "hits304": 0}
PLAT_B64 = base64.b64encode(b"debian-trixie-arm64\n").decode("ascii")

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path == "/repos/pegaverz/pi5-touch-home/releases/latest":
            if mode["release_404"]:
                self.send_response(404); self.end_headers(); return
            if mode["huge"]:
                self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
                self.wfile.write(b'{"body": "' + b"x" * (2 * 1024 * 1024) + b'"}'); return
            if self.headers.get("If-None-Match") == '"rel-1"':
                mode["hits304"] += 1
                self.send_response(304); self.send_header("ETag", '"rel-1"'); self.end_headers(); return
            body = json.dumps({
                "tag_name": "v0.2.0",
                "published_at": "2026-12-03T18:00:00Z",
                "body": "## Újdonságok\n- **Új funkció:** `valami`\n- Hibajavítás",
            }).encode()
            mode["hits200"] += 1
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("ETag", '"rel-1"'); self.end_headers()
            self.wfile.write(body)
        elif self.path.startswith("/repos/pegaverz/pi5-touch-home/contents/PLATFORM"):
            if mode["no_platform"]:
                self.send_response(404); self.end_headers(); return
            body = json.dumps({"encoding": "base64", "content": PLAT_B64}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(body)
        elif self.path.startswith("/repos/pegaverz/pi5-touch-home/compare/"):
            body = json.dumps({
                "status": mode["compare"],
                "ahead_by": 2 if mode["compare"] == "ahead" else 0,
                "behind_by": 1 if mode["compare"] == "behind" else 0,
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
assert "##" not in r1["notes"] and "**" not in r1["notes"] and "`" not in r1["notes"], r1["notes"]
print("  OK: stabil frissítés észlelve (v0.1.0 -> v0.2.0 + tiszta kiadási jegyzet)")

# PLATFORM jelölő nélküli kiadás -> no_release (nem ajánlja fel!)
mode["no_platform"] = True
r_np = app_update.check_github(dev_channel=False, api_base=api, version_path=ver_file, cache_path=cache_file)
assert r_np["available"] is False and r_np["status"] == "no_release" and r_np["notes"] == "", r_np
mode["no_platform"] = False
print("  OK: PLATFORM jelölő nélküli kiadás elutasítva (no_release)")

# ETag: a második lekérdezés feltételes (304), az eredmény ugyanaz, a korlátot nem fogyasztja
r1b = app_update.check_github(dev_channel=False, api_base=api, version_path=ver_file, cache_path=cache_file)
assert mode["hits200"] == 1 and mode["hits304"] >= 1, mode
assert r1b["available"] is True and r1b["latest_version"] == "v0.2.0" and "Új funkció" in r1b["notes"], r1b
print("  OK: ETag gyorsítótár: második kérés 304, ugyanaz az eredmény")

# write_cache=False: a hívó dönt a mentésről (generációszám a felületen)
os.unlink(cache_file)
app_update.check_github(dev_channel=False, api_base=api, version_path=ver_file, cache_path=cache_file, write_cache=False)
assert not os.path.exists(cache_file)
print("  OK: write_cache=False nem ír gyorsítótárat")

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

# Túl nagy válasz (2 MB) -> hiba, nem tölti be
mode["huge"] = True
rh = app_update.check_github(dev_channel=False, api_base=api, version_path=ver_file, cache_path=cache_file)
assert rh["status"] == "error" and "túl nagy" in rh["error"], rh
mode["huge"] = False
print("  OK: túl nagy GitHub válasz elutasítva (méretkorlát)")

# 404 (még nincs kiadás)
mode["release_404"] = True
r3 = app_update.check_github(dev_channel=False, api_base=api, version_path=ver_file, cache_path=cache_file)
assert r3["available"] is False and r3["status"] == "no_release", r3
print("  OK: 404 (nincs még kiadás) tisztán kezelve")

# Dev csatorna (dev ág): csak akkor jelez frissítést, ha tényleg újabb (ahead)
open(ver_file, "w").write("v0.1.0 1111111 2026-12-01\n")
mode["compare"] = "behind"
r4_old = app_update.check_github(dev_channel=True, api_base=api, version_path=ver_file, cache_path=cache_file)
assert r4_old["available"] is False and r4_old["status"] == "up_to_date", r4_old
mode["compare"] = "ahead"
r4 = app_update.check_github(dev_channel=True, api_base=api, version_path=ver_file, cache_path=cache_file)
assert r4["available"] is True and r4["latest_commit"] == dev_sha and r4["latest_date"], r4
print(f"  OK: dev csatorna (dev ág) észlelve (commit {dev_sha}, dátum {r4['latest_date']})")

# Vissza v0.1.0-ra a shell teszthez
open(ver_file, "w").write("v0.1.0\n")
srv.shutdown()
PY
# shellcheck disable=SC2181  # a heredocos python3 kilépési kódja: az if mögé nem fér el olvashatóan
[ $? -eq 0 ] && PASS=$((PASS + 10)) || FAIL=$((FAIL + 1))

echo "== 1a. Csatornaváltás: az elavult ellenőrzés eredménye eldobva (generációszám) =="
PTH_APP_UPDATE_FILE="$T/gen-cache.json" python3 - "$SRC_ROOT" <<'PY'
import os, sys, types
sys.path.insert(0, sys.argv[1])
import updates

said = []
p = updates.UpdatesPanel.__new__(updates.UpdatesPanel)
p.m = types.SimpleNamespace(SETTINGS={"updates": {"dev_channel": False}})
p.app = types.SimpleNamespace()
p.page = None
p.say = said.append          # a Rendszer › Frissítés lap fejléce helyett
p.refresh = lambda: None
p.app_state = None
p.app_checking = True
p._check_gen = 1
stable_res = {"channel": "stable", "available": True, "status": "update_available", "latest_version": "v9.9.9"}
dev_res = {"channel": "dev", "available": True, "status": "update_available", "latest_commit": "abcdef0"}
# Közben dev-re váltottak: új ellenőrzés indult (gen 2); a régi (gen 1, stabil) eredmény elavult
p.m.SETTINGS["updates"]["dev_channel"] = True
p._check_gen = 2
p._on_app_check_done(stable_res, True, 1)
assert p.app_state is None and p.app_checking and not os.path.exists(os.environ["PTH_APP_UPDATE_FILE"])
print("  OK: elavult (régi csatornás) eredmény eldobva, a gyorsítótár érintetlen")
p._on_app_check_done(dev_res, True, 2)
assert p.app_state == dev_res and not p.app_checking and p.has_app_update()
assert os.path.exists(os.environ["PTH_APP_UPDATE_FILE"])
print("  OK: az aktuális (dev) eredmény érvényes és mentve")
# A másik csatornára szóló, gyorsítótárból jött állapot nem számít frissítésnek
p.app_state = stable_res
assert not p.has_app_update()
print("  OK: más csatorna állapota nem jelez frissítést")
PY
# shellcheck disable=SC2181  # a heredocos python3 kilépési kódja: az if mögé nem fér el olvashatóan
[ $? -eq 0 ] && PASS=$((PASS + 3)) || FAIL=$((FAIL + 1))

echo "== 1b. Felület-őr: a frissítő kimenetének olvasása időkorláttal (updates.stream_root_cmd) =="
python3 - "$SRC_ROOT" <<'PY'
import sys, time
sys.path.insert(0, sys.argv[1])
import updates
lines = []
rc = updates.stream_root_cmd(["sh", "-c", "echo 'PROGRESS 40 Letöltés…'; echo REBOOT_REQUIRED=0; exit 3"], lines.append, 10)
assert rc == 3 and lines == ["PROGRESS 40 Letöltés…", "REBOOT_REQUIRED=0"], (rc, lines)
assert updates.parse_progress(lines[0]) == (0.4, "Letöltés…")
print("  OK: kimenet soronként, kilépési kód átadva")
t0 = time.monotonic()
rc = updates.stream_root_cmd(["sh", "-c", "echo 'PROGRESS 10 a'; sleep 20"], lambda _l: None, 1.5)
assert rc is None and time.monotonic() - t0 < 6, rc
print("  OK: őr: túl hosszú futásnál a felület nem vár tovább (None)")
PY
# shellcheck disable=SC2181  # a heredocos python3 kilépési kódja: az if mögé nem fér el olvashatóan
[ $? -eq 0 ] && PASS=$((PASS + 2)) || FAIL=$((FAIL + 1))

echo "== 1c. Frissítés utáni újratöltés felismerése (post_update.needs_reload, újratöltés nélkül) =="
mkdir -p "$T/pu-app" "$T/pu-run"
echo "v0.2.0 aaaaaaa 2026-12-04" > "$T/pu-app/VERSION"
sleep 1.2
sleep 60 &
FAKE_LABWC=$!
sleep 0.3
PTH_APP_DIR="$T/pu-app" XDG_RUNTIME_DIR="$T/pu-run" LABWC_PID="$FAKE_LABWC" python3 - "$SRC_ROOT" "$T/pu-app/VERSION" "$FAKE_LABWC" <<'PY'
import os, sys, time
sys.path.insert(0, sys.argv[1])
import post_update as pu
ver, labwc = sys.argv[2], int(sys.argv[3])
st = pu.proc_start_time(labwc)
assert st and abs(st - time.time()) < 5, st
assert pu.needs_reload() is False
print("  OK: normál indulás (a VERSION régebbi a munkamenetnél): nincs újratöltés")
assert pu.needs_reload() is False
time.sleep(0.05)
open(ver, "w").write("v0.2.1 bbbbbbb 2026-12-05\n")
assert pu.needs_reload() is True and pu.needs_reload() is True, "a félbemaradt újratöltést a következő indulás megismétli"
pu.mark_reloaded(pu.build_id()[0])
assert pu.needs_reload() is False
print("  OK: új változat a munkamenet közben: egyszer újratölt")
os.unlink(pu._stamp_path())
time.sleep(2.2)
open(ver, "w").write("v0.2.2 ccccccc 2026-12-06\n")
assert pu.needs_reload() is True
print("  OK: régi launcher frissített (nincs állapotfájl, a VERSION újabb a labwc-nél): újratölt")
PY
# shellcheck disable=SC2181  # a heredocos python3 kilépési kódja: az if mögé nem fér el olvashatóan
[ $? -eq 0 ] && PASS=$((PASS + 3)) || FAIL=$((FAIL + 1))
kill "$FAKE_LABWC" 2>/dev/null

ver_is() { [ "$(head -n1 "$FAKE_OPT/VERSION" 2>/dev/null | cut -d' ' -f1)" = "$1" ]; }
NEW_COPY="$T/new-root"
bash "$T/patch-root.sh" "$SRC_ROOT/pi5-touch-home-root" "$NEW_COPY"

echo "== 2. pi5-touch-home-root app-update: paraméter-ellenőrzés =="
SUDO_USER=testuser "$NEW_COPY" app-update badchan v0.2.0 testuser >/dev/null 2>&1; rc=$?
check "[ $rc -eq 64 ]" "rossz csatorna elutasítva (64)"
SUDO_USER=testuser "$NEW_COPY" app-update stable 'v0.2.0;id' testuser >/dev/null 2>&1; rc=$?
check "[ $rc -eq 64 ]" "parancsinjektálás a tagben elutasítva (64)"
SUDO_USER=testuser "$NEW_COPY" app-update dev '../etc/passwd' testuser >/dev/null 2>&1; rc=$?
check "[ $rc -eq 64 ]" "rossz dev ref elutasítva (64)"
SUDO_USER=testuser "$NEW_COPY" app-update stable v0.2.0 'root;id' >/dev/null 2>&1; rc=$?
check "[ $rc -eq 64 ]" "rossz felhasználó elutasítva (64)"
SUDO_USER=root "$NEW_COPY" app-update stable v0.2.0 root >/dev/null 2>&1; rc=$?
check "[ $rc -eq 64 ]" "root mint célfelhasználó elutasítva (64)"
SUDO_USER=masik "$NEW_COPY" app-update stable v0.2.0 testuser >/dev/null 2>&1; rc=$?
check "[ $rc -eq 64 ]" "más felhasználó nevében nem frissíthet (SUDO_USER != USER, 64)"
env -u SUDO_USER "$NEW_COPY" app-update stable v0.2.0 testuser >/dev/null 2>&1; rc=$?
check "[ $rc -eq 64 ]" "sudo nélkül (SUDO_USER hiányzik) elutasítva (64)"
SUDO_USER=testuser "$NEW_COPY" app-update stable v0.2.0 testuser extra >/dev/null 2>&1; rc=$?
check "[ $rc -eq 64 ]" "fölös paraméter elutasítva (64)"
check "[ ! -e '$REPO' ] && [ -z \"\$(ls -A '$FAKE_STATE/backups' 2>/dev/null)\" ]" "elutasított hívás semmit nem hozott létre"

echo "== 3. Kiinduló állapot: v0.1.0 a régi frissítővel, git klónból a felhasználó mappájában =="
git clone -q "$BARE" "$USRC"
git -C "$USRC" checkout -q v0.1.0
bash "$USRC/config.sh" >/dev/null
check "ver_is v0.1.0" "v0.1.0 telepítve"
if [ -f "$OLD_ROOT" ]; then
    check "! grep -q '^APP_LOCK_FILE=' '$FAKE_OPT/pi5-touch-home-root'" "a telepített frissítő a régi ($OLD_REF)"
else
    echo "  FIGYELEM: a régi frissítő ($OLD_REF) nem érhető el – az átállás az új frissítővel fut" >&2
fi

echo "== 4. Átállás: a régi frissítő telepíti az újat (v0.1.0 -> v0.2.0) =="
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT="$(SUDO_USER=testuser "$FAKE_OPT/pi5-touch-home-root" app-update stable v0.2.0 testuser 2>&1)"; rc=$?
check "[ $rc -eq 0 ]" "v0.2.0 frissítés sikeres a régi frissítővel (rc=0)"
check "ver_is v0.2.0" "VERSION frissült v0.2.0-ra"
check "grep -q '^APP_LOCK_FILE=' '$FAKE_OPT/pi5-touch-home-root'" "az új frissítő települt"
check "echo \"\$OUT\" | grep -qx 'REBOOT_REQUIRED=0'" "változatlan packages.txt -> REBOOT_REQUIRED=0"

# A felhasználó ezután a saját mappájában fejleszt: helyi fájl, módosított fájl, és egy
# „mérgezett” config.sh, aminek rootként SOHA nem szabad lefutnia
echo "saját munka" > "$USRC/MY_WORK.txt"
echo "HELYI MÓDOSÍTÁS" > "$USRC/packages.txt"
cat > "$USRC/config.sh" <<EOF
#!/bin/bash
: > "$T/POISON"
EOF
U_HEAD="$(git -C "$USRC" rev-parse HEAD)"
user_dir_intact() {
    [ -f "$USRC/MY_WORK.txt" ] && grep -qx 'HELYI MÓDOSÍTÁS' "$USRC/packages.txt" &&
        grep -q POISON "$USRC/config.sh" && [ "$(git -C "$USRC" rev-parse HEAD)" = "$U_HEAD" ] &&
        [ ! -e "$T/POISON" ]
}

echo "== 5. Új frissítő, első futás: hibás v0.3.0 -> saját tároló létrejön, rollback v0.2.0-ra =="
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT_F1="$(SUDO_USER=testuser "$FAKE_OPT/pi5-touch-home-root" app-update stable v0.3.0 testuser 2>&1)"; rc=$?
check "[ $rc -ne 0 ]" "hibás v0.3.0 nem 0 kóddal tért vissza"
check "[ -d '$REPO/.git' ] && [ \"\$(stat -c %a '$REPO')\" = 700 ]" "saját tároló létrejött (0700)"
check "ver_is v0.2.0" "rollback: VERSION visszaállt v0.2.0-ra"
check "[ ! -e '$FAKE_OPT/only-in-v0.3.0' ]" "rollback: a hibás változat fájljai eltűntek a /opt-ból"
check "grep -q '^APP_LOCK_FILE=' '$FAKE_OPT/pi5-touch-home-root'" "rollback: az új frissítő maradt"
check "[ \"\$(cat '$FAKE_OPT/source-dir')\" = '$REPO' ]" "rollback: az előző változat a saját tárolóból települt újra"
check "[ \"\$(cat '$FAKE_STATE/app-installed')\" = '$B_SHA' ]" "rollback: telepített commit feljegyezve (v0.2.0)"
check "[ ! -e '$FAKE_OPT.failed' ] && [ ! -e '$FAKE_OPT.rollback' ]" "rollback: nincs maradék ideiglenes mappa"
check "echo \"\$OUT_F1\" | grep -q 'visszaállít'" "magyar visszaállítási üzenet megjelent"
check "user_dir_intact" "a felhasználó mappája érintetlen, belőle semmi nem futott"

echo "== 6. Új -> dev ($DEV_SHA, packages.txt változás -> REBOOT_REQUIRED=1) =="
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT_DEV="$(SUDO_USER=testuser "$FAKE_OPT/pi5-touch-home-root" app-update dev "$DEV_SHA" testuser 2>&1)"; rc=$?
check "[ $rc -eq 0 ]" "dev frissítés sikeres (rc=0)"
check "ver_is v0.2.0-dev" "dev változat települt"
check "echo \"\$OUT_DEV\" | grep -qx 'REBOOT_REQUIRED=1'" "packages.txt változás -> REBOOT_REQUIRED=1"
check "[ \"\$(cat '$FAKE_STATE/app-installed')\" = '$C_FULL' ]" "telepített commit feljegyezve"
check "user_dir_intact" "a felhasználó mappája érintetlen"

echo "== 7. Tovább az újról: dev ág legfrissebb (a tárolóba csempészett git horog nem fut) =="
mkdir -p "$REPO/.git/hooks"
printf '#!/bin/sh\n: > "%s"\n' "$T/HOOK" > "$REPO/.git/hooks/post-checkout"
chmod +x "$REPO/.git/hooks/post-checkout"
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT_DEV2="$(SUDO_USER=testuser "$FAKE_OPT/pi5-touch-home-root" app-update dev dev testuser 2>&1)"; rc=$?
check "[ $rc -eq 0 ]" "dev -> dev2 frissítés sikeres (rc=0)"
check "ver_is v0.2.0-dev2" "dev2 változat települt"
check "echo \"\$OUT_DEV2\" | grep -qx 'REBOOT_REQUIRED=0'" "változatlan csomagok -> REBOOT_REQUIRED=0"
check "[ ! -e '$T/HOOK' ]" "git horog nem futott (core.hooksPath=/dev/null)"
check "user_dir_intact" "a felhasználó mappája érintetlen"

echo "== 7b. Újratelepítés: ugyanaz a dev commit (rövid sha) ugyanazon az úton =="
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT_RE="$(SUDO_USER=testuser "$FAKE_OPT/pi5-touch-home-root" app-update dev "${E_FULL:0:7}" testuser 2>&1)"; rc=$?
check "[ $rc -eq 0 ]" "azonos commit újratelepítése sikeres (rc=0)"
check "ver_is v0.2.0-dev2" "újratelepítés után is dev2"
check "[ \"\$(cat '$FAKE_STATE/app-installed')\" = '$E_FULL' ]" "újratelepítés: telepített commit változatlan"
check "echo \"\$OUT_RE\" | grep -qx 'REBOOT_REQUIRED=0'" "újratelepítés: REBOOT_REQUIRED=0"
check "user_dir_intact" "a felhasználó mappája érintetlen"

echo "== 8. Hibás v0.3.0 a saját tárolóból -> rollback dev2-re =="
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT_F2="$(SUDO_USER=testuser "$FAKE_OPT/pi5-touch-home-root" app-update stable v0.3.0 testuser 2>&1)"; rc=$?
check "[ $rc -eq 3 ]" "hibás v0.3.0: rc=3 (visszaállítva)"
check "echo \"\$OUT_F2\" | grep -q 'visszaállít'" "magyar visszaállítási üzenet (saját tárolóból)"
check "ver_is v0.2.0-dev2" "rollback: dev2 visszaállt"
check "[ \"\$(git -C '$REPO' rev-parse HEAD)\" = '$E_FULL' ]" "rollback: a tároló is az előző commiton"
check "[ \"\$(cat '$FAKE_STATE/app-installed')\" = '$E_FULL' ]" "rollback: telepített commit = dev2"
check "[ ! -e '$FAKE_OPT/only-in-v0.3.0' ]" "rollback: a hibás változat fájljai eltűntek"
check "user_dir_intact" "a felhasználó mappája érintetlen"

echo "== 9. Vissza stabilra (dev2 -> v0.2.0) =="
SUDO_USER=testuser "$FAKE_OPT/pi5-touch-home-root" app-update stable v0.2.0 testuser >/dev/null 2>&1; rc=$?
check "[ $rc -eq 0 ] && ver_is v0.2.0" "stabil v0.2.0 visszaállítás sikeres"

echo "== 10. Hálózati hiba (elérhetetlen tároló) -> semmi nem változik =="
NET_COPY="$T/net-root"
bash "$T/patch-root.sh" "$SRC_ROOT/pi5-touch-home-root" "$NET_COPY" "$T/nincs-ilyen.git"
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT_N="$(SUDO_USER=testuser "$NET_COPY" app-update dev dev testuser 2>&1)"; rc=$?
check "[ $rc -eq 2 ]" "fetch hiba: rc=2"
check "ver_is v0.2.0" "fetch hiba: a telepítés változatlan"
check "echo \"\$OUT_N\" | grep -q 'nem változott'" "fetch hiba: magyar üzenet (nem változott)"
check "[ \"\$(git -C '$REPO' rev-parse HEAD)\" = '$B_SHA' ]" "fetch hiba: a tároló a telepített commiton maradt"
# shellcheck disable=SC2012  # kötött, a program által adott fájlnevek; az időrendhez / listázáshoz ls kell
NB="$(ls -1d "$FAKE_STATE"/backups/prev-* 2>/dev/null | wc -l)"
check "[ $NB -le 2 ]" "legfeljebb 2 biztonsági mentés marad ($NB)"

no_pending() { [ ! -e "$FAKE_STATE/app-update-pending" ]; }
wait_file() { local i=0; while [ ! -e "$1" ] && [ $i -lt 100 ]; do sleep 0.2; i=$((i + 1)); done; [ -e "$1" ]; }
set_remote_dev() { git -C "$BARE" update-ref refs/heads/dev "$1"; }
start_slow() {
    set_remote_dev "$SLOW_SHA"
    rm -f "$T/CFG_RUNNING" "$T/cfg.pid"
    SUDO_USER=testuser "$FAKE_OPT/pi5-touch-home-root" app-update dev "$SLOW_SHA" testuser >"$T/slow.out" 2>&1 &
    SLOW_PID=$!
    wait_file "$T/CFG_RUNNING"
}

echo "== 10b. Zár: futó frissítés mellett a második elutasítva (75), utána a zár felszabadul =="
start_slow
check "[ -e '$T/CFG_RUNNING' ]" "a lassú frissítés elindult (config.sh fut)"
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT_L="$(SUDO_USER=testuser "$FAKE_OPT/pi5-touch-home-root" app-update stable v0.2.0 testuser 2>&1)"; rc=$?
check "[ $rc -eq 75 ]" "második frissítés közben: rc=75"
check "echo \"\$OUT_L\" | grep -q 'Már fut egy frissítés'" "magyar üzenet: már fut egy frissítés"
"$FAKE_OPT/pi5-touch-home-root" update check >/dev/null 2>&1; rc=$?
check "[ $rc -eq 75 ]" "Linux ellenőrzés frissítés közben kimarad (75)"

echo "== 10c. Megszakítás (TERM) a config.sh alatt -> az előző változat vissza =="
CFGP="$(cat "$T/cfg.pid" 2>/dev/null)"
kill -TERM "$SLOW_PID"; wait "$SLOW_PID"; rc=$?
check "[ $rc -eq 3 ]" "megszakított frissítés: rc=3 (visszaállítva)"
check "ver_is v0.2.0" "megszakítás után v0.2.0 maradt"
check "[ ! -e '$FAKE_OPT/only-in-v0.2.0-slow' ]" "a félig telepített fájlok eltűntek a /opt-ból"
check "no_pending" "nincs félbemaradt-jelző"
check "[ -n '$CFGP' ] && ! kill -0 '$CFGP' 2>/dev/null" "a config.sh is leállt"
check "grep -q 'megszakítva' '$T/slow.out'" "magyar üzenet: megszakítva"
check "[ \"\$(cat '$FAKE_STATE/app-installed')\" = '$B_SHA' ]" "telepített commit = v0.2.0"

echo "== 10d. Áramszünet (KILL mindenre) a config.sh alatt -> indításkori helyreállítás =="
start_slow
CFGP="$(cat "$T/cfg.pid" 2>/dev/null)"
kill -KILL "$SLOW_PID" 2>/dev/null; kill -KILL -- "-$CFGP" 2>/dev/null; wait "$SLOW_PID" 2>/dev/null
check "[ -e '$FAKE_STATE/app-update-pending' ] && [ -e '$FAKE_OPT/only-in-v0.2.0-slow' ]" "félbemaradt állapot: jelző + félig új /opt"
"$FAKE_OPT/pi5-touch-home-root" app-update-recover >/dev/null 2>&1; rc=$?
check "[ $rc -eq 0 ]" "app-update-recover: rc=0"
check "ver_is v0.2.0 && [ ! -e '$FAKE_OPT/only-in-v0.2.0-slow' ]" "helyreállítás: v0.2.0 vissza a mentésből"
check "no_pending" "helyreállítás után nincs jelző"
check "[ \"\$(cat '$FAKE_STATE/app-installed')\" = '$B_SHA' ]" "helyreállítás: telepített commit = v0.2.0"
"$FAKE_OPT/pi5-touch-home-root" app-update-recover >/dev/null 2>&1; rc=$?
check "[ $rc -eq 0 ]" "app-update-recover jelző nélkül: semmi dolga (rc=0)"

echo "== 10e. Áramszünet után közvetlenül a következő frissítés javít (helyreállítás + frissítés) =="
start_slow
CFGP="$(cat "$T/cfg.pid" 2>/dev/null)"
kill -KILL "$SLOW_PID" 2>/dev/null; kill -KILL -- "-$CFGP" 2>/dev/null; wait "$SLOW_PID" 2>/dev/null
set_remote_dev "$E_FULL"
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT_N2="$(SUDO_USER=testuser "$FAKE_OPT/pi5-touch-home-root" app-update dev dev testuser 2>&1)"; rc=$?
check "[ $rc -eq 0 ]" "következő frissítés sikeres (rc=0)"
check "echo \"\$OUT_N2\" | grep -q 'Félbemaradt frissítés helyreállítása'" "előbb a félbemaradt frissítést állította helyre"
check "ver_is v0.2.0-dev2 && [ ! -e '$FAKE_OPT/only-in-v0.2.0-slow' ]" "dev2 települt, nincs maradék"
check "no_pending" "nincs jelző"
# shellcheck disable=SC2012  # kötött, a program által adott fájlnevek; az időrendhez / listázáshoz ls kell
NB="$(ls -1d "$FAKE_STATE"/backups/prev-* 2>/dev/null | wc -l)"
check "[ $NB -le 2 ]" "legfeljebb 2 biztonsági mentés marad ($NB)"
SUDO_USER=testuser "$FAKE_OPT/pi5-touch-home-root" app-update stable v0.2.0 testuser >/dev/null 2>&1; rc=$?
check "[ $rc -eq 0 ] && ver_is v0.2.0" "a háttérben maradt démon nem tartja a zárat (újabb frissítés megy)"

echo "== 10f. Az új telepítés hibás (root segéd szintaxishiba) -> visszaállítás =="
set_remote_dev "$BROKEN_SHA"
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT_B="$(SUDO_USER=testuser "$FAKE_OPT/pi5-touch-home-root" app-update dev "$BROKEN_SHA" testuser 2>&1)"; rc=$?
set_remote_dev "$E_FULL"
check "[ $rc -eq 3 ]" "hibás telepítés: rc=3"
check "ver_is v0.2.0 && bash -n '$FAKE_OPT/pi5-touch-home-root'" "a működő v0.2.0 és root segéd visszaállt"
check "echo \"\$OUT_B\" | grep -q 'root segéd'" "üzenet: a root segéd hibás"
check "no_pending && [ \"\$(cat '$FAKE_STATE/app-installed')\" = '$B_SHA' ]" "nincs jelző, telepített commit = v0.2.0"

echo "== 10g. Áramszünet maradékai (git *.lock, ideiglenes mappák) nem akasztják meg =="
: > "$REPO/.git/index.lock"; : > "$REPO/.git/HEAD.lock"
mkdir -p "$REPO.new.999" "$FAKE_OPT.failed"
SUDO_USER=testuser "$FAKE_OPT/pi5-touch-home-root" app-update dev dev testuser >/dev/null 2>&1; rc=$?
check "[ $rc -eq 0 ] && ver_is v0.2.0-dev2" "frissítés a maradékok ellenére sikeres"
check "[ ! -e '$REPO/.git/index.lock' ] && [ ! -e '$REPO.new.999' ] && [ ! -e '$FAKE_OPT.failed' ]" "a maradékok eltűntek"

echo "== 10h. Sérült saját tároló -> új klón magától =="
rm -rf "$REPO/.git/objects/pack" "$REPO/.git/objects/"??
SUDO_USER=testuser "$FAKE_OPT/pi5-touch-home-root" app-update stable v0.2.0 testuser >/dev/null 2>&1; rc=$?
check "[ $rc -eq 0 ] && ver_is v0.2.0" "sérült tárolóval is frissít (új klón)"
check "[ \"\$(git -C '$REPO' rev-parse HEAD)\" = '$B_SHA' ] && [ \"\$(stat -c %a '$REPO')\" = 700 ]" "az új tároló a v0.2.0-n, 0700"

echo "== 10i. A /opt két mv között tűnt el (exch nélküli rés) -> helyreáll =="
cp -a "$FAKE_OPT" "$FAKE_OPT.rollback"; mv "$FAKE_OPT" "$FAKE_OPT.failed"
"$FAKE_OPT.rollback/pi5-touch-home-root" app-update-recover >/dev/null 2>&1; rc=$?
check "[ $rc -eq 0 ] && ver_is v0.2.0 && [ ! -e '$FAKE_OPT.rollback' ] && [ ! -e '$FAKE_OPT.failed' ]" "a /opt visszakerült, maradék nélkül"

echo "== 10j. Elakadó hálózat (a szerver nem válaszol) -> időkorlát, semmi nem változik =="
HANG_PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')"
python3 -c 'import socket, sys, time
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", int(sys.argv[1]))); s.listen(8)
conns = []
end = time.time() + 60
s.settimeout(1)
while time.time() < end:
    try:
        conns.append(s.accept()[0])
    except OSError:
        pass' "$HANG_PORT" &
HANG_PID=$!
sleep 0.5
HANG_COPY="$T/hang-root"
bash "$T/patch-root.sh" "$SRC_ROOT/pi5-touch-home-root" "$HANG_COPY" "http://127.0.0.1:$HANG_PORT/repo.git"
sed -i 's/^GIT_NET_TIMEOUT=.*/GIT_NET_TIMEOUT=4/' "$HANG_COPY"
T0=$(date +%s)
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT_H="$(SUDO_USER=testuser "$HANG_COPY" app-update stable v0.2.0 testuser 2>&1)"; rc=$?
DT=$(( $(date +%s) - T0 ))
kill "$HANG_PID" 2>/dev/null
check "[ $rc -eq 2 ] && [ $DT -lt 30 ]" "elakadó szerver: rc=2, ${DT} mp alatt feladta"
check "ver_is v0.2.0 && no_pending" "elakadó szerver: a telepítés változatlan"
check "echo \"\$OUT_H\" | grep -q 'nem változott'" "elakadó szerver: magyar üzenet"

echo "== 10k. Munkamenet-fájl (labwc autostart) változott -> REBOOT_REQUIRED=1 =="
set_remote_dev "$AUTO_SHA"
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT_A="$(SUDO_USER=testuser "$FAKE_OPT/pi5-touch-home-root" app-update dev "$AUTO_SHA" testuser 2>&1)"; rc=$?
check "[ $rc -eq 0 ] && echo \"\$OUT_A\" | grep -qx 'REBOOT_REQUIRED=1'" "autostart változás: REBOOT_REQUIRED=1"
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT_A2="$(SUDO_USER=testuser "$FAKE_OPT/pi5-touch-home-root" app-update dev "$AUTO_SHA" testuser 2>&1)"; rc=$?
set_remote_dev "$E_FULL"
check "[ $rc -eq 0 ] && echo \"\$OUT_A2\" | grep -qx 'REBOOT_REQUIRED=0'" "ugyanaz újratelepítve: REBOOT_REQUIRED=0"

echo "== 10l. Piszkos saját tároló (módosított fájl, idegen fájl, mérgezett config.sh) -> tiszta checkout =="
echo "HELYI SZEMÉT" >> "$REPO/packages.txt"
: > "$REPO/IDEGEN.txt"; mkdir -p "$REPO/src/idegen"; : > "$REPO/src/idegen/x.py"
printf '#!/bin/bash\n: > "%s"\n' "$T/POISON_REPO" > "$REPO/config.sh"
SUDO_USER=testuser "$FAKE_OPT/pi5-touch-home-root" app-update stable v0.2.0 testuser >/dev/null 2>&1; rc=$?
check "[ $rc -eq 0 ] && ver_is v0.2.0" "piszkos tárolóval is a kiadás települ (rc=$rc)"
check "[ ! -e '$T/POISON_REPO' ]" "a tárolóban átírt config.sh nem futott"
check "[ -z \"\$(git -C '$REPO' status --porcelain --ignored 2>/dev/null)\" ] && [ \"\$(git -C '$REPO' rev-parse HEAD)\" = '$B_SHA' ]" "a tároló tiszta és a v0.2.0-n áll"
check "grep -qx 'pkg-a' '$FAKE_OPT/packages.txt'" "a telepített packages.txt a commitból jött"

echo "== 10m. K1 biztonság: downgrade-tiltás, PLATFORM-jelölő és ág-ellenőrzés (main / dev) =="
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT_DG="$(SUDO_USER=testuser "$FAKE_OPT/pi5-touch-home-root" app-update stable v0.1.0 testuser 2>&1)"; rc=$?
check "[ $rc -eq 2 ] && echo \"\$OUT_DG\" | grep -q 'visszalépés' && ver_is v0.2.0" "stabil downgrade (v0.2.0 -> v0.1.0) elutasítva"
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT_NP="$(SUDO_USER=testuser "$FAKE_OPT/pi5-touch-home-root" app-update stable v0.2.1-noplatform testuser 2>&1)"; rc=$?
check "[ $rc -eq 2 ] && echo \"\$OUT_NP\" | grep -q 'PLATFORM' && ver_is v0.2.0" "PLATFORM jelölő nélküli kiadás (v0.2.1-noplatform) elutasítva"
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT_NM="$(SUDO_USER=testuser "$FAKE_OPT/pi5-touch-home-root" app-update stable v0.2.9-devonly testuser 2>&1)"; rc=$?
check "[ $rc -eq 2 ] && echo \"\$OUT_NM\" | grep -q 'origin/main' && ver_is v0.2.0" "nem main ági tag (v0.2.9-devonly) elutasítva stabil csatornán"
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT_ND="$(SUDO_USER=testuser "$FAKE_OPT/pi5-touch-home-root" app-update dev "$SLOW_SHA" testuser 2>&1)"; rc=$?
check "[ $rc -eq 2 ] && echo \"\$OUT_ND\" | grep -q 'origin/dev' && ver_is v0.2.0" "nem origin/dev ági commit elutasítva dev csatornán"

echo "== 10n. Ubuntu-védelem: meglévő Ubuntus gépen se stabil, se dev csatornán nem települ =="
FAKE_OS_UBU="$T/os-release-ubuntu"
cat > "$FAKE_OS_UBU" <<'EOF'
PRETTY_NAME="Ubuntu 26.10"
NAME="Ubuntu"
VERSION_ID="26.10"
VERSION_CODENAME=stonking
ID=ubuntu
ID_LIKE=debian
EOF
UBU_ROOT="$T/ubu-root"
bash "$T/patch-root.sh" "$SRC_ROOT/pi5-touch-home-root" "$UBU_ROOT" "$T/remote.git" "$FAKE_OS_UBU"
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT_US="$(SUDO_USER=testuser "$UBU_ROOT" app-update stable v0.2.0 testuser 2>&1)"; rc=$?
check "[ $rc -eq 2 ] && echo \"\$OUT_US\" | grep -q 'trixie' && ! echo \"\$OUT_US\" | grep -q 'v0.4.0' && ver_is v0.2.0" "új app-update Ubuntun (stabil): megtagadva trixie üzenettel"
# shellcheck disable=SC2034  # a check() eval-lel olvassa
OUT_UD="$(SUDO_USER=testuser "$UBU_ROOT" app-update dev dev testuser 2>&1)"; rc=$?
check "[ $rc -eq 2 ] && echo \"\$OUT_UD\" | grep -q 'trixie' && ! echo \"\$OUT_UD\" | grep -q 'v0.4.0' && ver_is v0.2.0" "új app-update Ubuntun (dev): megtagadva trixie üzenettel"

echo "== 11. Felhasználói adatok =="
check "grep -q 'KEEP_ME' '$FAKE_HOME/.config/pi5-touch-home/settings.json'" "settings.json érintetlenül megmaradt"
check "grep -q 'secret-keep' '$FAKE_HOME/.config/pi5-touch-home/speaker.json'" "speaker.json érintetlenül megmaradt"
check "grep -q 'ITestKey' '$FAKE_HOME/.ssh/authorized_keys'" "authorized_keys érintetlenül megmaradt"
check "user_dir_intact" "a fejlesztői mappa (~/pi5-touch-home) érintetlen"

echo
echo "Eredmény: $PASS OK, $FAIL HIBA"
[ "$FAIL" -eq 0 ]
