#!/bin/bash
# Homokozó teszt az Android navigációhoz (android.py, nav.py, waydroid_input.py,
# pi5-touch-home-root paraméterek, config.sh sablonok). Root nélkül fut!
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
if [ -f "$HERE/src/nav.py" ]; then
    SRC_ROOT="$HERE/src"
    REPO_ROOT="$HERE"
elif [ -f "$HERE/../src/nav.py" ]; then
    SRC_ROOT="$(cd "$HERE/../src" && pwd)"
    REPO_ROOT="$(cd "$HERE/.." && pwd)"
else
    echo "Nem található a src/ mappa" >&2
    exit 1
fi

T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT

PASS=0
FAIL=0
ok() { PASS=$((PASS + 1)); echo "  OK: $1"; }
bad() { FAIL=$((FAIL + 1)); echo "  HIBA: $1" >&2; }

echo "== 1. android.ensure_waydroid_props + nav.py + waydroid_input.py tesztek =="
python3 - "$SRC_ROOT" "$T" <<'PY'
import os, stat, subprocess, sys, threading, time
src_root, tmp = sys.argv[1:3]
sys.path.insert(0, src_root)
os.environ["PTH_TEST"] = "1"
os.environ["PTH_WD_SOCK"] = os.path.join(tmp, "wd.sock")
os.environ["PTH_WD_LOCK"] = os.path.join(tmp, "wd.lock")

import android
import nav
import waydroid_input

# 1a. ensure_waydroid_props + density_for_window / recommended_density
cfg_p = os.path.join(tmp, "waydroid.cfg")
prop_p = os.path.join(tmp, "waydroid_base.prop")
with open(cfg_p, "w", encoding="utf-8") as f:
    f.write("[waydroid]\narch = arm64\n\n[properties]\n")
with open(prop_p, "w", encoding="utf-8") as f:
    f.write("sys.use_memfd=true\nro.adb.secure=1\n")

assert android.density_for_window(1280, 661) == 175
assert 661 * 160 / android.density_for_window(1280, 661) >= 600
assert android.density_for_window(1920, 992) == 264
assert 992 * 160 / android.density_for_window(1920, 992) >= 600

fake_home = os.path.join(tmp, "fake_home")
os.makedirs(os.path.join(fake_home, ".config/pi5-touch-home/waybar"), exist_ok=True)
open(os.path.join(fake_home, ".config/pi5-touch-home/display.json"), "w").write('{"mode": "1280x720"}')
open(os.path.join(fake_home, ".config/pi5-touch-home/waybar/config.jsonc"), "w").write('{"height": 59}')
assert android.recommended_density(fake_home) == 164

assert android.ensure_waydroid_props(cfg_p, prop_p, density=175) is True
assert android.ensure_waydroid_props(cfg_p, prop_p, density=175) is False, "idempotens"
assert "qemu.hw.mainkeys = 1" in open(cfg_p, encoding="utf-8").read()
assert "ro.sf.lcd_density = 175" in open(cfg_p, encoding="utf-8").read()
assert "qemu.hw.mainkeys=1\n" in open(prop_p, encoding="utf-8").read()
assert "ro.sf.lcd_density=175\n" in open(prop_p, encoding="utf-8").read()
print("  OK: ensure_waydroid_props + density_for_window (175 dpi -> 604.3 dp, idempotens)")

# 1b. is_android_app_id
for aid in ("Waydroid", "waydroid", "waydroid.com.android.vending", "waydroid.com.google.android.youtube"):
    assert nav.is_android_app_id(aid) is True, aid
for aid in ("", None, "chromium", "chrome-www.youtube.com__-Default", "org.gnome.Nautilus", "mywaydroid"):
    assert nav.is_android_app_id(aid) is False, aid
print("  OK: is_android_app_id felismerés")

# 1c. nav.go_back útválasztás (mock wlrctl, wtype, sudo)
log_file = os.path.join(tmp, "calls.log")
bin_dir = os.path.join(tmp, "bin")
os.makedirs(bin_dir, exist_ok=True)
state_file = os.path.join(tmp, "active.txt")

def write_exe(name, content):
    p = os.path.join(bin_dir, name)
    with open(p, "w", encoding="utf-8") as f:
        f.write(content)
    os.chmod(p, 0o755)
    return p

wlrctl_mock = write_exe("wlrctl", f"""#!/bin/sh
cat "{state_file}"
""")
wtype_mock = write_exe("wtype", f"""#!/bin/sh
echo "wtype:$*" >> "{log_file}"
""")
sudo_mock = write_exe("sudo", f"""#!/bin/sh
echo "sudo:$*" >> "{log_file}"
""")
env_save = os.environ["PATH"]
os.environ["PATH"] = bin_dir + ":" + env_save

for active, expected in [
    ("waydroid.com.android.vending: Google Play Store\n", "sudo:-n /opt/root waydroid-back"),
    ("Waydroid: Waydroid\n", "sudo:-n /opt/root waydroid-back"),
    ("", "wtype:-k Escape"),
    ("chromium: YouTube - Chromium\n", "wtype:-M alt -k Left -m alt"),
]:
    open(state_file, "w", encoding="utf-8").write(active)
    open(log_file, "w", encoding="utf-8").write("")
    rc = nav.go_back(from_keybind=False, wlrctl_bin=wlrctl_mock, wtype_bin=wtype_mock, root_helper="/opt/root")
    assert rc == 0, rc
    got = open(log_file, encoding="utf-8").read().strip()
    assert got == expected, f"active={active!r} got={got!r} want={expected!r}"
os.environ["PATH"] = env_save
print("  OK: nav.go_back útválasztás (Android / Launcher / Chromium)")

# 1d. waydroid_input tartós csatorna + késésmérés mock héjjal
mock_shell = write_exe("mock_android_sh", """#!/bin/sh
while IFS= read -r line; do
    case "$line" in
        *__PTH_OK__*) echo "__PTH_OK__" ;;
    esac
done
""")
sock_p = os.environ["PTH_WD_SOCK"]
lock_p = os.environ["PTH_WD_LOCK"]
t = threading.Thread(
    target=waydroid_input.run_daemon,
    kwargs={"attach_argv": [mock_shell], "sock_path": sock_p, "lock_path": lock_p},
    daemon=True,
)
t.start()
for _ in range(50):
    if os.path.exists(sock_p):
        break
    time.sleep(0.02)
assert os.path.exists(sock_p), "socket nem jött létre"
assert stat.S_IMODE(os.stat(sock_p).st_mode) == 0o600, "socket jogosultság nem 0600"

running = lambda: "RUNNING"
t0 = time.monotonic()
for _ in range(10):
    assert waydroid_input.send_action("back", sock_path=sock_p, state_fn=running) == 0
dt_ms = (time.monotonic() - t0) * 1000.0 / 10.0
assert dt_ms < 50.0, f"túl lassú: {dt_ms:.1f} ms"
assert waydroid_input.send_action("invalid", sock_path=sock_p) == 64
print(f"  OK: waydroid_input tartós csatorna (átlag {dt_ms:.2f} ms/kérés, mód 0600)")

# 1e. Fagyott Android: előbb ébresztés, utána pontosan EGY küldés; leállt Androidnál nincs küldés
assert waydroid_input.CLIENT_TIMEOUT_S > 2 * waydroid_input.SERVER_SEND_TIMEOUT_S + 3.0
assert nav.WAYDROID_BACK_TIMEOUT_S > waydroid_input.CLIENT_TIMEOUT_S
cstate = {"st": "FROZEN", "wakes": 0}
def fake_state():
    return cstate["st"]
def fake_ensure():
    cstate["wakes"] += 1
    cstate["st"] = "RUNNING"
    return True
sent = []
orig_try = waydroid_input._try_socket_ex
def counting_try(action, sock_path=None, timeout=None):
    res = orig_try(action, sock_path=sock_path)
    sent.append(res)
    return res
waydroid_input._try_socket_ex = counting_try
assert waydroid_input.send_action("back", sock_path=sock_p, state_fn=fake_state, ensure_fn=fake_ensure) == 0
assert cstate["wakes"] == 1 and sent == ["ok"], (cstate, sent)
cstate["st"] = "STOPPED"; sent.clear()
assert waydroid_input.send_action("back", sock_path=sock_p, state_fn=fake_state, ensure_fn=fake_ensure) == 1
assert sent == [], sent
waydroid_input._try_socket_ex = orig_try
print("  OK: waydroid_input fagyott Androidnál ébreszt és egyszer küld, leállt Androidnál nem küld")

# 1f. A démon leáll, ha a konténer nem RUNNING (kérésre 'err'), a zárfájlt pedig NEM törli
sock2 = os.path.join(tmp, "wd2.sock")
lock2 = os.path.join(tmp, "wd2.lock")
dstate = {"st": "RUNNING"}
t2 = threading.Thread(
    target=waydroid_input.run_daemon,
    kwargs={"attach_argv": [mock_shell], "sock_path": sock2, "lock_path": lock2,
            "state_fn": lambda: dstate["st"]},
    daemon=True,
)
t2.start()
for _ in range(50):
    if os.path.exists(sock2):
        break
    time.sleep(0.02)
assert waydroid_input._try_socket("back", sock_path=sock2) is True
dstate["st"] = "STOPPED"
assert waydroid_input._try_socket("back", sock_path=sock2) is False
t2.join(5.0)
assert not t2.is_alive(), "a démon nem állt le STOPPED állapotnál"
assert not os.path.exists(sock2), "a socket megmaradt"
assert os.path.exists(lock2), "a zárfájlt nem szabad törölni"

# Tétlenségi leállás (idle_exit_s)
sock3 = os.path.join(tmp, "wd3.sock")
t3 = threading.Thread(
    target=waydroid_input.run_daemon,
    kwargs={"attach_argv": [mock_shell], "sock_path": sock3, "lock_path": os.path.join(tmp, "wd3.lock"),
            "idle_exit_s": 0.5},
    daemon=True,
)
t3.start()
t3.join(5.0)
assert not t3.is_alive(), "a démon nem állt le tétlenség után"
print("  OK: waydroid_input démon tiszta leállása (STOPPED, tétlenség), a zárfájl megmarad")

# 1g. nav.go_back: wlrctl hiba -> nem küld semmit; Launcher app_id -> Escape
fail_wlrctl = write_exe("wlrctl_fail", "#!/bin/sh\nexit 1\n")
open(log_file, "w", encoding="utf-8").write("")
os.environ["PATH"] = bin_dir + ":" + env_save
rc = nav.go_back(wlrctl_bin=fail_wlrctl, wtype_bin=wtype_mock, root_helper="/opt/root")
assert rc == 1 and open(log_file, encoding="utf-8").read().strip() == "", "wlrctl hibánál nem szabad küldeni"
open(state_file, "w", encoding="utf-8").write("io.pi5touchhome.Launcher: Pi5 Touch Home\n")
rc = nav.go_back(wlrctl_bin=wlrctl_mock, wtype_bin=wtype_mock, root_helper="/opt/root")
assert rc == 0 and open(log_file, encoding="utf-8").read().strip() == "wtype:-k Escape"
os.environ["PATH"] = env_save
st, aid, _ = nav.active_toplevel_ex(wlrctl_bin=fail_wlrctl)
assert st == "error" and aid is None
print("  OK: nav.go_back (wlrctl hiba: nincs küldés; Launcher app_id: Escape)")

# 1h. android._labwc_keys_safe: wtype csak Waydroid / Launcher előtérnél
safe = android._labwc_keys_safe
wins = lambda: ["waydroid.com.android.vending"]
assert safe(active_fn=lambda: ("ok", "waydroid.com.android.vending", ""), windows_fn=wins) is True
assert safe(active_fn=lambda: ("ok", "io.pi5touchhome.Launcher", ""), windows_fn=wins) is True
assert safe(active_fn=lambda: ("empty", None, ""), windows_fn=wins) is True
assert safe(active_fn=lambda: ("ok", "chromium", ""), windows_fn=wins) is False
assert safe(active_fn=lambda: ("error", None, ""), windows_fn=wins) is False
assert safe(active_fn=lambda: ("ok", "waydroid", ""), windows_fn=lambda: []) is False
seq = iter([("ok", "chromium", ""), ("ok", "waydroid.com.android.vending", "")])
assert safe(wait_s=0.5, active_fn=lambda: next(seq), windows_fn=wins) is True
print("  OK: _apply_labwc_mode fókusz-ellenőrzés (idegen app / wlrctl hiba esetén nincs wtype)")
PY
# shellcheck disable=SC2181  # a heredocos python3 kilépési kódja: az if mögé nem fér el olvashatóan
[ $? -eq 0 ] && PASS=$((PASS + 8)) || FAIL=$((FAIL + 1))

echo "== 2. pi5-touch-home-root waydroid-back / waydroid-tune / waydroid-info paraméter-ellenőrzés =="
bash "$SRC_ROOT/pi5-touch-home-root" waydroid-back extra >/dev/null 2>&1; rc=$?
if [ "$rc" -eq 64 ]; then
    ok "waydroid-back extra paraméter elutasítva (64)"
else
    bad "waydroid-back extra paraméter rc=$rc (várt: 64)"
fi
bash "$SRC_ROOT/pi5-touch-home-root" waydroid-info extra >/dev/null 2>&1; rc=$?
if [ "$rc" -eq 64 ]; then
    ok "waydroid-info extra paraméter elutasítva (64)"
else
    bad "waydroid-info extra paraméter rc=$rc (várt: 64)"
fi

if [ -f "$REPO_ROOT/config.sh" ] && [ -f "$SRC_ROOT/launcher.py" ]; then
    echo "== 3. config.sh rc.xml + waybar JSON érvényesség =="
    python3 - "$REPO_ROOT/config.sh" "$SRC_ROOT/launcher.py" <<'PY'
import json, os, re, subprocess, sys, xml.etree.ElementTree as ET
cfg, lpy = sys.argv[1:3]
s = open(cfg, encoding="utf-8").read()
rc_m = re.search(r"(?:cat > |put_file )\"\$APP/labwc/rc\.xml(?:\.tpl)?\"[^\n]*<<'EOF'\n(.*?)\nEOF\n", s, re.S)
wb_m = re.search(r"(?:cat > |put_file )\"\$APP/waybar/config\.jsonc\"[^\n]*<<'EOF'\n(.*?)\nEOF\n", s, re.S)
assert rc_m and wb_m
kb = subprocess.check_output([sys.executable, lpy, "--keybinds"], text=True, env=dict(os.environ, PTH_SETTINGS="/nonexistent"))
rc_xml = rc_m.group(1).replace("<!--APP-KEYBINDS-->", kb.rstrip())
ET.fromstring(rc_xml)
wb = json.loads(wb_m.group(1))
assert "nav.py back" in wb["custom/back"]["on-click"]
print("  OK: rc.xml érvényes XML és waybar/config.jsonc érvényes JSON")
PY
    # shellcheck disable=SC2181  # a heredocos python3 kilépési kódja: az if mögé nem fér el olvashatóan
    [ $? -eq 0 ] && PASS=$((PASS + 1)) || FAIL=$((FAIL + 1))
fi

echo
echo "Eredmény: $PASS OK, $FAIL HIBA"
[ "$FAIL" -eq 0 ]
