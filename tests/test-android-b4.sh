#!/bin/bash
# Homokozó teszt a B4 (Android extrák) funkcióihoz. Root nélkül fut!
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
if [ -f "$HERE/src/android.py" ]; then
    SRC_ROOT="$HERE/src"
    REPO_ROOT="$HERE"
elif [ -f "$HERE/../src/android.py" ]; then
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

echo "== 1. Dinamikus sűrűség, props, settings, app_modes, alvás, vágólap =="
python3 - "$SRC_ROOT" "$T" <<'PY'
import json, os, sys
src_root, tmp = sys.argv[1:3]
sys.path.insert(0, src_root)
os.environ["PTH_TEST"] = "1"

import android
import android_sleep
import display
import settings
import waydroid_pyclip

# 1a. Dinamikus sűrűség (mindig >= 600 dp, nincs 180-as korlát)
for w, h, want in [(1280, 661, 175), (1920, 992, 264), (1920, 1010, 268), (1280, 650, 173)]:
    got = android.density_for_window(w, h)
    assert got == want, f"{w}x{h}: got {got}, want {want}"
    assert h * 160 / got >= 600.0
assert android.recommended_density  # smoke

fh = os.path.join(tmp, "h1")
os.makedirs(os.path.join(fh, ".config/pi5-touch-home/waybar"), exist_ok=True)
open(os.path.join(fh, ".config/pi5-touch-home/display.json"), "w").write('{"mode": "1920x1080", "scale_factor": 1.0}')
open(os.path.join(fh, ".config/pi5-touch-home/waybar/config.jsonc"), "w").write('{"height": 88}')
assert android.recommended_density(fh) == 246

cfg_p = os.path.join(tmp, "waydroid.cfg")
prop_p = os.path.join(tmp, "waydroid_base.prop")
open(cfg_p, "w").write("[waydroid]\narch = arm64\n\n[properties]\npersist.waydroid.multi_windows = true\n")
open(prop_p, "w").write("sys.use_memfd=true\npersist.waydroid.multi_windows=true\n")
assert android.ensure_waydroid_props(cfg_p, prop_p, home_dir=fh) is True
assert android.ensure_waydroid_props(cfg_p, prop_p, home_dir=fh) is False
prop_txt = open(prop_p).read()
assert "qemu.hw.mainkeys=1\n" in prop_txt
assert "ro.sf.lcd_density=246\n" in prop_txt
assert "persist.waydroid.multi_windows=false\n" in prop_txt
assert "persist.waydroid.no_background_subsurface=true\n" in prop_txt
assert "ro.surface_flinger.has_wide_color_display=false\n" in prop_txt
assert "ro.surface_flinger.use_color_management=false\n" in prop_txt
assert "ro.surface_flinger.has_HDR_display=false\n" in prop_txt
assert "persist.sys.timezone=" in prop_txt
cfg_txt = open(cfg_p).read()
assert "persist.waydroid.multi_windows = false\n" in cfg_txt
assert "persist.waydroid.no_background_subsurface = true\n" in cfg_txt
assert "ro.surface_flinger.has_wide_color_display = false\n" in cfg_txt
assert "ro.surface_flinger.has_hdr_display = false\n" in cfg_txt

# Duplikált kis-/nagybetűs kulcs (pl. korábbi has_HDR_display + has_hdr_display) javítása
dup_cfg = os.path.join(tmp, "dup_waydroid.cfg")
open(dup_cfg, "w").write(cfg_txt + "ro.surface_flinger.has_HDR_display = false\n")
assert android.ensure_waydroid_props(dup_cfg, prop_p, home_dir=fh) is True
assert android.ensure_waydroid_props(dup_cfg, prop_p, home_dir=fh) is False
import configparser as _cp
_strict = _cp.ConfigParser()
_strict.read(dup_cfg, encoding="utf-8")
assert _strict["properties"]["ro.surface_flinger.has_hdr_display"] == "false"
print("  OK: dinamikus sűrűség (1080p->246) és ensure_waydroid_props (multi_windows=false, no_background_subsurface=true)")

# 1b. settings.py validálás (sleep_minutes, app_modes, keep_enabled_apps)
sf = os.path.join(fh, ".config/pi5-touch-home/settings.json")
raw = {
    "android": {
        "autostart": True,
        "fixed_window": False,
        "sleep_minutes": 999,  # érvénytelen -> visszaáll 10-re
        "app_modes": {"com.android.vending": "portrait", "bad;pkg": "portrait", "com.google.android.youtube": "invalid"},
        "keep_enabled_apps": ["com.android.deskclock", "bad/pkg", "com.android.deskclock"],
    }
}
open(sf, "w").write(json.dumps(raw))
loaded = settings.load(sf)
assert loaded["android"]["sleep_minutes"] == 10
assert loaded["android"]["app_modes"] == {"com.android.vending": "portrait"}
assert loaded["android"]["keep_enabled_apps"] == ["com.android.deskclock"]

raw["android"]["sleep_minutes"] = 30
open(sf, "w").write(json.dumps(raw))
assert settings.load(sf)["android"]["sleep_minutes"] == 30
print("  OK: settings.py android mezők validálása")

# 1c. labwc álló/fekvő ablakgeometria, felső sáv magasság és ideiglenes toggle_window
assert display.titlebar_height(0.6667) == 44
assert display.titlebar_height(1.0) == 66
assert display.portrait_geometry(1280, 720, 59, bar_h=54) == (372, 607, 454)
assert display.portrait_geometry(1920, 1080, 88, bar_h=80) == (558, 912, 681)
assert android.app_window_geometry("com.android.vending", settings_path=sf, home_dir=fh) == ("portrait", 558, 926)
assert android.app_window_geometry("com.google.android.youtube", settings_path=sf, home_dir=fh) == ("landscape", 1920, 926)
kb_720 = display.android_keybinds_xml(1280, 720, 59, bar_h=54)
assert 'key="W-A-l"' in kb_720 and 'key="W-A-r"' in kb_720 and 'key="W-A-p"' in kb_720
assert '<query identifier="waydroid*" />' in kb_720
assert '<action name="ResizeTo" width="372" height="607" />' in kb_720
assert '<action name="MoveTo" x="454" y="0" />' in kb_720
rules_xml = display.android_window_rules_xml(1280, 720, 59, bar_h=54, settings_path=sf)
assert 'identifier="waydroid*" serverDecoration="yes"' in rules_xml
assert 'serverDecoration="no"' not in rules_xml

# Ideiglenes ▢ váltás nem módosítja a settings.json-t
os.environ["PTH_SETTINGS"] = sf
android.set_runtime_state("com.google.android.youtube", "landscape", home_dir=fh)
assert android.toggle_window(home_dir=fh) is True
assert android.get_runtime_state(home_dir=fh)["mode"] == "portrait"
assert settings.load(sf)["android"]["app_modes"] == {"com.android.vending": "portrait"}
assert android.toggle_window(home_dir=fh) is True
assert android.get_runtime_state(home_dir=fh)["mode"] == "landscape"
assert android.close_active(home_dir=fh) is True
assert android.get_runtime_state(home_dir=fh) == {}
print("  OK: labwc és Android egyablakos geometria, felső sáv, toggle_window és close_active")

# 1d. tune_plan és letiltott appok listája
dis, keep = android.tune_plan(sf)
assert "com.android.deskclock" not in dis
assert "com.google.android.googlequicksearchbox" in dis
assert "com.google.android.projection.gearhead" in dis
assert "com.google.android.apps.turbo" in dis
assert "com.android.vending" not in dis
assert "com.google.android.gms" not in dis
assert keep == ["com.android.deskclock"]
print("  OK: android.tune_plan tiszteletben tartja a keep_enabled_apps, gearhead és turbo listát")

# 1e. list_installed_apps (.desktop + ikon PNG)
app_dir = os.path.join(fh, ".local/share/applications")
icon_dir = os.path.join(fh, ".local/share/waydroid/data/icons")
os.makedirs(app_dir, exist_ok=True)
os.makedirs(icon_dir, exist_ok=True)
open(os.path.join(icon_dir, "com.google.android.youtube.png"), "wb").write(b"\x89PNG\r\n\x1a\n")
open(os.path.join(app_dir, "waydroid.com.google.android.youtube.desktop"), "w").write(
    "[Desktop Entry]\nType=Application\nName=YouTube\nIcon=" + os.path.join(icon_dir, "com.google.android.youtube.png") + "\n"
)
apps = android.list_installed_apps(home_dir=fh)
assert len(apps) == 1 and apps[0]["package"] == "com.google.android.youtube" and apps[0]["name"] == "YouTube"
assert apps[0]["icon"].endswith("com.google.android.youtube.png")
print("  OK: list_installed_apps névvel és saját ikonnal")

# 1f. AndroidSleepManager állapotgép (lejátszás alatt nem fagyaszt, koppintásra ébred)
fake_time = [1000.0]
state = {"win": None, "cstate": "RUNNING", "playing": False, "sleep_m": 10, "frozen_cnt": 0, "unfrozen_cnt": 0}
def freeze():
    state["cstate"] = "FROZEN"; state["frozen_cnt"] += 1; return True
def unfreeze():
    state["cstate"] = "RUNNING"; state["unfrozen_cnt"] += 1; return True

wake_heals = []
mgr = android_sleep.AndroidSleepManager(
    get_sleep_minutes=lambda: state["sleep_m"],
    active_window_fn=lambda: state["win"],
    container_state_fn=lambda: state["cstate"],
    is_playing_fn=lambda: state["playing"],
    freeze_fn=freeze,
    unfreeze_fn=unfreeze,
    wake_heal_fn=lambda: wake_heals.append(1),
    now_fn=lambda: fake_time[0],
)
assert mgr.step() == "idle_waiting"
fake_time[0] += 599
assert mgr.step() == "idle_waiting"
state["playing"] = True
fake_time[0] += 10
assert mgr.step() == "playing"
assert state["cstate"] == "RUNNING"
fake_time[0] += 35
state["playing"] = False
assert mgr.step() == "frozen_now"
assert state["cstate"] == "FROZEN" and state["frozen_cnt"] == 1
state["win"] = "waydroid.com.google.android.youtube"
assert mgr.step() == "unfrozen"
assert state["cstate"] == "RUNNING" and state["unfrozen_cnt"] == 1
__import__("time").sleep(0.05)
assert len(wake_heals) == 1
state["sleep_m"] = 0
state["win"] = None
fake_time[0] += 1200
assert mgr.step() == "disabled"
print("  OK: AndroidSleepManager (tétlen->fagyaszt, lejátszás védelme, koppintásra ébred)")

# 1f2. FROZEN/STOPPED -> RUNNING (pl. csempéről, másik folyamatból indított app) nem fagy vissza azonnal
state.update({"win": None, "cstate": "FROZEN", "playing": False, "sleep_m": 5})
act_age = {"age": None}
mgr2 = android_sleep.AndroidSleepManager(
    get_sleep_minutes=lambda: state["sleep_m"],
    active_window_fn=lambda: state["win"],
    container_state_fn=lambda: state["cstate"],
    is_playing_fn=lambda: state["playing"],
    freeze_fn=freeze,
    unfreeze_fn=unfreeze,
    now_fn=lambda: fake_time[0],
    activity_age_fn=lambda: act_age["age"],
)
mgr2.last_fg_ts = fake_time[0] - 3600  # régóta tétlen
assert mgr2.step() == "frozen"
state["cstate"] = "RUNNING"  # külső ébresztés (android.py launch)
fake_time[0] += 0.4
assert mgr2.step() == "idle_waiting", "frissen ébredt Androidot nem szabad visszafagyasztani"
fake_time[0] += 299
assert mgr2.step() == "idle_waiting"
# Közben (másik folyamatból) app indult: a root ébresztési jelzője friss -> nem fagyaszt
fake_time[0] += 10
act_age["age"] = 5.0
before = state["frozen_cnt"]
assert mgr2.step() == "idle_waiting" and state["frozen_cnt"] == before
# Lejátszás-ellenőrzés alatt előkerült Android ablak -> nem fagyaszt
act_age["age"] = None
fake_time[0] += 400
def playing_then_window():
    state["win"] = "waydroid.com.google.android.youtube"
    return False
mgr2._is_playing_fn = playing_then_window
assert mgr2.step() == "active_fg" and state["frozen_cnt"] == before
# wake_if_needed a valódi állapotot nézi: kívülről lefagyasztott konténernél is jelez a szálnak
mgr2._assumed_frozen = False
mgr2._wake_evt.clear()
mgr2.wake_if_needed()
assert mgr2._wake_evt.is_set()
print("  OK: AndroidSleepManager nem fagyaszt induló / frissen ébredt / aktív appot (1.6)")

# 1f3. detailed_status: telepített rendszernél a 'waydroid status' hibája nem 'not_installed'
orig = (android.is_installed, android.container_active, android._run, android._root_container_state)
android.is_installed = lambda: True
android.container_active = lambda: True
android._root_container_state = lambda: None
android._run = lambda cmd, timeout=10: (1, "", "timeout")
assert android.detailed_status() == "unknown"
android._run = lambda cmd, timeout=10: (1, "", "WayDroid is not initialized")
assert android.detailed_status() == "not_installed"
android._run = lambda cmd, timeout=10: (0, "Session:\tRUNNING\nContainer:\tFROZEN\n", "")
assert android.detailed_status() == "frozen"
for root_st, want in (("RUNNING", "running"), ("FROZEN", "frozen"), ("STOPPED", "stopped")):
    android._root_container_state = lambda s=root_st: s
    android._run = lambda cmd, timeout=10: (_ for _ in ()).throw(AssertionError("nem kell waydroid status"))
    assert android.detailed_status() == want
android.is_installed, android.container_active, android._run, android._root_container_state = orig
print("  OK: detailed_status (root waydroid-state elsődleges, időtúllépés = unknown) (1.9)")

# 1f4. Könyvtár csatolás valódi állapota a mountinfo alapján (1.10)
lib_home = os.path.join(tmp, "libhome")
lib_target = os.path.join(lib_home, ".local/share/waydroid/data/media/0/Könyvtár")
os.makedirs(lib_target, exist_ok=True)
real_t = os.path.realpath(lib_target).replace(" ", "\\040")
mi = os.path.join(tmp, "mountinfo")
st_f = os.path.join(tmp, "android-library")
def mstate(line, status=None):
    open(mi, "w", encoding="utf-8").write("22 1 0:21 / /proc rw,nosuid shared:5 - proc proc rw\n" + line)
    if status is None:
        if os.path.exists(st_f):
            os.remove(st_f)
    else:
        open(st_f, "w").write(status + " 1700000000\n")
    return android.library_mount_state(lib_home, mountinfo_path=mi, status_path=st_f)
assert mstate(f"300 29 179:2 /home/u/Könyvtár {real_t} rw,relatime,idmapped shared:1 - ext4 /dev/sda2 rw\n") == "idmap"
assert mstate(f"300 29 0:55 / {real_t} rw,nosuid,nodev,relatime shared:1 - fuse.bindfs /home/u/Könyvtár rw\n") == "bindfs"
assert mstate(f"300 29 179:2 /home/u/Könyvtár {real_t} rw,relatime shared:1 - ext4 /dev/sda2 rw\n") == "plain"
assert mstate("") == "none"
assert mstate("", status="failed") == "failed"
assert mstate(f"300 29 179:2 /home/u/Könyvtár {real_t} rw,relatime,idmapped - ext4 /dev/sda2 rw\n", status="failed") == "idmap"
print("  OK: library_mount_state (idmapped / bindfs / sima bind / sikertelen) (1.10)")

# 1f5. SessionLock: egyszerre csak egy Android-indítás (1.7)
lk_p = os.path.join(tmp, "session.lock")
with android.SessionLock(wait_s=0, path=lk_p) as a:
    assert a.ok
    waited = []
    t_l = __import__("time").monotonic()
    with android.SessionLock(wait_s=0.4, path=lk_p, on_wait=lambda: waited.append(1)) as b:
        assert not b.ok and waited == [1]
    assert __import__("time").monotonic() - t_l >= 0.35
with android.SessionLock(wait_s=0, path=lk_p) as c:
    assert c.ok
print("  OK: SessionLock (második indítás vár / időkorlát után feladja)")

# 1f6. netd_broken helyreállító újraindítás korlát (legfeljebb 1x, utána csak naplóz)
orig_st = (android.detailed_status, android.is_boot_completed, android.heal_network,
           android._stop_session_locked, android.sync_tune, android._net_restart_flag_path, android._user_home)
nh_home = os.path.join(tmp, "nh_home")
nh_flag = os.path.join(tmp, "nh_restart.flag")
stops = [0]
android.detailed_status = lambda: "running"
android.is_boot_completed = lambda: True
android.heal_network = lambda timeout=20: "netd_broken"
android._stop_session_locked = lambda: (stops.__setitem__(0, stops[0] + 1), (True, ""))[1]
android.sync_tune = lambda *a, **k: True
android._net_restart_flag_path = lambda home_dir=None: nh_flag
android._user_home = lambda: nh_home
os.environ["XDG_RUNTIME_DIR"] = tmp
try:
    ok1, _ = android._start_session_locked(12, None)
    ok2, msg2 = android._start_session_locked(12, None)
    assert ok1 is True and ok2 is True and stops[0] == 1, f"stops={stops[0]} várható=1"
    log_txt = open(os.path.join(nh_home, ".cache/pi5-touch-home/android-net.log"), encoding="utf-8").read()
    assert "kihagyva" in log_txt
finally:
    (android.detailed_status, android.is_boot_completed, android.heal_network,
     android._stop_session_locked, android.sync_tune, android._net_restart_flag_path, android._user_home) = orig_st
print("  OK: netd_broken helyreállító újraindítás legfeljebb 1x fut, utána naplóz")

# 1g. Közös vágólap (waydroid_pyclip mock wl-copy/wl-paste)
clip_file = os.path.join(tmp, "clip.txt")
mime_file = os.path.join(tmp, "mime.txt")
bin_dir = os.path.join(tmp, "bin")
os.makedirs(bin_dir, exist_ok=True)
wl_copy = os.path.join(bin_dir, "wl-copy")
wl_paste = os.path.join(bin_dir, "wl-paste")
open(wl_copy, "w").write(f"""#!/bin/sh
if [ "$1" = "--clear" ]; then : > "{clip_file}"; : > "{mime_file}"; exit 0; fi
cat > "{clip_file}"
printf 'text/plain;charset=utf-8\\n' > "{mime_file}"
""")
open(wl_paste, "w").write(f"""#!/bin/sh
if [ "$1" = "--list-types" ]; then cat "{mime_file}" 2>/dev/null || true; exit 0; fi
cat "{clip_file}" 2>/dev/null || true
""")
os.chmod(wl_copy, 0o755); os.chmod(wl_paste, 0o755)
os.environ["PTH_WL_COPY"] = wl_copy
os.environ["PTH_WL_PASTE"] = wl_paste
# homokozó: saját runtime mappa és HOME (a valódi wayland-0 / napló érintetlen)
import socket as _so
rt = os.path.join(tmp, "rt")
os.makedirs(rt, exist_ok=True)
_wl_srv = _so.socket(_so.AF_UNIX, _so.SOCK_STREAM)
_wl_srv.bind(os.path.join(rt, "wayland-0"))
_wl_srv.listen(8)
os.environ["XDG_RUNTIME_DIR"] = rt
os.environ.pop("WAYLAND_DISPLAY", None)
os.environ["HOME"] = os.path.join(tmp, "home-clip")

waydroid_pyclip.copy("Árvíztűrő tükörfúrógép 🍲")
assert waydroid_pyclip.paste() == "Árvíztűrő tükörfúrógép 🍲"
open(mime_file, "w").write("image/png\n")
assert waydroid_pyclip.paste() == ""
waydroid_pyclip.copy("")
assert open(clip_file).read() == ""
print("  OK: waydroid_pyclip (UTF-8 oda-vissza, nem-szöveges MIME védelem)")

# 1h. Vágólap: 1 MB-os korlát, dinamikus wayland-* socket, hibanapló (6.4)
clip_log = os.path.join(tmp, "home-clip", ".cache/pi5-touch-home/clipboard.log")
big = "á" * (waydroid_pyclip.MAX_CLIP_BYTES // 2 + 10)          # > 1 MB UTF-8-ban
waydroid_pyclip.copy("előző tartalom")
waydroid_pyclip.copy(big)
assert open(clip_file, encoding="utf-8").read() == "előző tartalom", "a túl nagy szöveg nem kerülhet a vágólapra"
assert "túl nagy szöveg" in open(clip_log, encoding="utf-8").read()
exact = "x" * waydroid_pyclip.MAX_CLIP_BYTES                       # pont 1 MB még átmegy
waydroid_pyclip.copy(exact)
assert waydroid_pyclip.paste() == exact
open(clip_file, "w").write("y" * (waydroid_pyclip.MAX_CLIP_BYTES + 1))
open(mime_file, "w").write("text/plain;charset=utf-8\n")
assert waydroid_pyclip.paste() == "", "a túl nagy vágólap nem mehet át Androidra"
assert "túl nagy vágólap" in open(clip_log, encoding="utf-8").read()
print("  OK: waydroid_pyclip 1 MB-os korlát mindkét irányban (+ napló)")

# dinamikus socket: a wayland-0 eltűnik, egy wayland-3 él → azt választja
_wl_srv.close(); os.unlink(os.path.join(rt, "wayland-0"))
open(os.path.join(rt, "wayland-1"), "w").close()                  # nem socket: kihagyja
_wl3 = _so.socket(_so.AF_UNIX, _so.SOCK_STREAM)
_wl3.bind(os.path.join(rt, "wayland-3")); _wl3.listen(8)
open(os.path.join(rt, "wayland-3.lock"), "w").close()
assert waydroid_pyclip.find_wayland_display() == "wayland-3"
assert waydroid_pyclip._wayland_env()["WAYLAND_DISPLAY"] == "wayland-3"
os.environ["WAYLAND_DISPLAY"] = "wayland-0"                       # elavult beállítás
assert waydroid_pyclip._wayland_env()["WAYLAND_DISPLAY"] == "wayland-3"
_wl3.close(); os.unlink(os.path.join(rt, "wayland-3"))
assert waydroid_pyclip.find_wayland_display() is None
waydroid_pyclip._wayland_env()
assert "nincs élő Wayland socket" in open(clip_log, encoding="utf-8").read()
# hiányzó wl-copy: nem száll el, naplóz
os.environ["PTH_WL_COPY"] = os.path.join(tmp, "nincs-wl-copy")
waydroid_pyclip.copy("x")
assert "nem indítható" in open(clip_log, encoding="utf-8").read()
print("  OK: waydroid_pyclip dinamikus wayland-* socket, hibák a clipboard.log-ban")
PY
# shellcheck disable=SC2181  # a heredocos python3 kilépési kódja: az if mögé nem fér el olvashatóan
[ $? -eq 0 ] && PASS=$((PASS + 14)) || FAIL=$((FAIL + 1))

echo "== 2. pi5-touch-home-root B4 parancsok paraméter-ellenőrzése =="
for bad_cmd in \
    "waydroid-state extra" \
    "waydroid-freeze extra" \
    "waydroid-unfreeze extra" \
    "waydroid-net-heal extra" \
    "waydroid-playing extra" \
    "android-app-enable" \
    "android-app-enable bad;pkg" \
    "android-app-disable bad/pkg" \
    "android-mount u1 extra" \
    "android-window" \
    "android-window bad com.android.vending landscape 1280 607" \
    "android-window active extra extra" \
    "android-window close" \
    "android-window close bad;pkg" \
    "android-window launch bad;pkg landscape 1280 607" \
    "android-window launch com.android.vending invalid 1280 607" \
    "android-window launch com.android.vending portrait 100 607" \
    "android-window launch com.android.vending portrait 372 100"
do
    # shellcheck disable=SC2086
    bash "$SRC_ROOT/pi5-touch-home-root" $bad_cmd >/dev/null 2>&1; rc=$?
    if [ "$rc" -eq 64 ]; then
        ok "elutasítva (64): $bad_cmd"
    else
        bad "hibás rc=$rc (várt: 64): $bad_cmd"
    fi
done

echo "== 3. config.sh rc.xml XML + android_window_rules_xml érvényesség =="
if [ -f "$REPO_ROOT/config.sh" ] && [ -f "$SRC_ROOT/launcher.py" ]; then
    python3 - "$REPO_ROOT/config.sh" "$SRC_ROOT" "$T" <<'PY'
import os, re, subprocess, sys, xml.etree.ElementTree as ET
cfg, src_root, tmp = sys.argv[1:4]
sys.path.insert(0, src_root)
import display

s = open(cfg, encoding="utf-8").read()
rc_m = re.search(r"(?:cat > |put_file )\"\$APP/labwc/rc\.xml(?:\.tpl)?\"[^\n]*<<'EOF'\n(.*?)\nEOF\n", s, re.S)
assert rc_m and "<!--ANDROID-WINDOW-RULES-->" in rc_m.group(1) and "<!--ANDROID-KEYBINDS-->" in rc_m.group(1)
assert "<layout>icon:shade,desk,max,iconify,menu,close</layout>" in rc_m.group(1)
assert "<name>pi5-touch-home</name>" in rc_m.group(1)
assert '<context name="Iconify">' in rc_m.group(1)
assert '<context name="Maximize">' in rc_m.group(1)
assert '<context name="Close">' in rc_m.group(1)
assert '<query identifier="waydroid*" />' in rc_m.group(1)
assert '<query identifier="Waydroid" />' not in rc_m.group(1)
assert '<action name="ToggleAlwaysOnBottom" />' in rc_m.group(1)
assert 'fixedPosition="yes"' in rc_m.group(1)
assert '<snapping>' in rc_m.group(1) and '<topMaximize>yes</topMaximize>' in rc_m.group(1)
assert '<minimumArea>36</minimumArea>' in rc_m.group(1)
kb = subprocess.check_output([sys.executable, os.path.join(src_root, "launcher.py"), "--keybinds"],
                             text=True, env=dict(os.environ, PTH_SETTINGS="/nonexistent"))
sf = os.path.join(tmp, "s.json")
open(sf, "w").write('{"android": {"fixed_window": false, "app_modes": {"com.android.vending": "portrait"}}}')
akb = display.android_keybinds_xml(1280, 720, 59, bar_h=54)
rules = display.android_window_rules_xml(1280, 720, 59, bar_h=54, settings_path=sf)
rc_xml = (rc_m.group(1)
          .replace("<!--APP-KEYBINDS-->", kb.rstrip())
          .replace("<!--ANDROID-KEYBINDS-->", akb)
          .replace("<!--ANDROID-WINDOW-RULES-->", rules))
ET.fromstring(rc_xml)
print("  OK: rc.xml érvényes XML, érintéses ablakkezeléssel, rétegződéssel és waydroid* illesztéssel")
PY
    # shellcheck disable=SC2181  # a heredocos python3 kilépési kódja: az if mögé nem fér el olvashatóan
    [ $? -eq 0 ] && PASS=$((PASS + 1)) || FAIL=$((FAIL + 1))
fi

echo "== 4. Szintaxis-ellenőrzés (bash -n, py_compile) =="
SYN_OK=1
for f in "$SRC_ROOT"/*.py; do
    python3 -m py_compile "$f" || SYN_OK=0
done
for f in "$SRC_ROOT/pi5-touch-home-root" "$SRC_ROOT/pi5-touch-home-check" "$SRC_ROOT/pi5-touch-home-uninstall"; do
    bash -n "$f" || SYN_OK=0
done
if [ -f "$REPO_ROOT/config.sh" ]; then
    for f in "$REPO_ROOT/config.sh" "$REPO_ROOT/setup.sh" "$REPO_ROOT/android.sh"; do
        bash -n "$f" || SYN_OK=0
    done
fi
# shellcheck disable=SC2015  # az ok/bad/st= ág nem bukhat el, így az A && B || C itt if-then-else
[ "$SYN_OK" = 1 ] && ok "minden Python és bash fájl szintaxisa érvényes" || bad "szintaktikai hiba"

echo "== 5. android-tune homokozó (friss Waydroid könyvtár, idempotencia, Play Áruház visszaállítás) =="
AT="$T/android-tune"
mkdir -p "$AT/state" "$AT/home/.config/pi5-touch-home/waybar" "$AT/wd" "$AT/bin" "$AT/data"
printf '{"mode":"1920x1080","scale_factor":1.0}\n' > "$AT/home/.config/pi5-touch-home/display.json"
printf '{"height":88}\n' > "$AT/home/.config/pi5-touch-home/waybar/config.jsonc"
printf '{"android":{"keep_enabled_apps":["com.android.deskclock"]}}\n' > "$AT/home/.config/pi5-touch-home/settings.json"
printf '[waydroid]\narch = arm64\n\n[properties]\npersist.waydroid.multi_windows = true\n' > "$AT/wd/waydroid.cfg"
printf 'sys.use_memfd=true\npersist.waydroid.multi_windows=true\n' > "$AT/wd/waydroid_base.prop"

# Mock Android belső állapot fájlok
printf 'en-US\n' > "$AT/data/system_locales"
printf 'en-US\n' > "$AT/data/persist_sys_locale"
printf '1.0\n' > "$AT/data/window_animation_scale"
printf '1.0\n' > "$AT/data/transition_animation_scale"
printf '1.0\n' > "$AT/data/animator_duration_scale"
printf '1\n' > "$AT/data/accelerometer_rotation"
printf '0\n' > "$AT/data/user_rotation"
printf '175\n' > "$AT/data/density"
printf '1280,607\n' > "$AT/data/display_size_forced"
printf 'package:com.google.android.googlequicksearchbox\npackage:com.android.deskclock\npackage:com.android.vending\n' > "$AT/data/enabled_pkgs"
printf '' > "$AT/data/disabled_pkgs"
: > "$AT/data/ops.log"

cat > "$AT/bin/waydroid" <<'EOF'
#!/bin/sh
exit 0
EOF
cat > "$AT/bin/lxc-info" <<'EOF'
#!/bin/sh
echo "RUNNING"
EOF
cat > "$AT/bin/lxc-attach" <<EOF
#!/bin/bash
last=""
for arg in "\$@"; do last="\$arg"; done
case "\$last" in
    sys.boot_completed) echo "1"; exit 0 ;;
esac
# Futtassuk a belső shell scriptet mock Android parancsokkal
MOCK_BIN="$AT/android_bin"
mkdir -p "\$MOCK_BIN"
cat > "\$MOCK_BIN/getprop" <<'MS'
#!/bin/bash
case "\$1" in
    sys.boot_completed) echo "1" ;;
    persist.sys.locale) cat "$AT/data/persist_sys_locale" 2>/dev/null || echo "" ;;
    *) echo "" ;;
esac
MS
cat > "\$MOCK_BIN/setprop" <<'MS'
#!/bin/bash
if [ "\$1" = "persist.sys.locale" ]; then
    echo "setprop \$1 \$2" >> "$AT/data/ops.log"
    printf '%s\n' "\$2" > "$AT/data/persist_sys_locale"
fi
MS
cat > "\$MOCK_BIN/settings" <<'MS'
#!/bin/bash
if [ "\$1" = "get" ]; then
    cat "$AT/data/\$3" 2>/dev/null || echo "null"
elif [ "\$1" = "put" ]; then
    echo "settings put \$2 \$3 \$4" >> "$AT/data/ops.log"
    printf '%s\n' "\$4" > "$AT/data/\$3"
fi
MS
cat > "\$MOCK_BIN/wm" <<'MS'
#!/bin/bash
if [ "\$1" = "density" ] && [ -z "\$2" ]; then
    echo "Physical density: 180"
    echo "Override density: \$(cat "$AT/data/density")"
elif [ "\$1" = "density" ]; then
    echo "wm density \$2" >> "$AT/data/ops.log"
    printf '%s\n' "\$2" > "$AT/data/density"
elif [ "\$1" = "size" ] && [ "\$2" = "reset" ]; then
    echo "wm size reset" >> "$AT/data/ops.log"
    printf 'null\n' > "$AT/data/display_size_forced"
fi
MS
cat > "\$MOCK_BIN/pm" <<'MS'
#!/bin/bash
if [ "\$1" = "list" ] && [ "\$3" = "-e" ]; then
    cat "$AT/data/enabled_pkgs"
elif [ "\$1" = "list" ] && [ "\$3" = "-d" ]; then
    cat "$AT/data/disabled_pkgs"
elif [ "\$1" = "disable-user" ]; then
    pkg="\${@: -1}"
    echo "pm disable \$pkg" >> "$AT/data/ops.log"
    grep -vx "package:\$pkg" "$AT/data/enabled_pkgs" > "$AT/data/enabled_pkgs.tmp" || true
    mv "$AT/data/enabled_pkgs.tmp" "$AT/data/enabled_pkgs"
    printf 'package:%s\n' "\$pkg" >> "$AT/data/disabled_pkgs"
elif [ "\$1" = "enable" ]; then
    pkg="\${@: -1}"
    echo "pm enable \$pkg" >> "$AT/data/ops.log"
    grep -vx "package:\$pkg" "$AT/data/disabled_pkgs" > "$AT/data/disabled_pkgs.tmp" || true
    mv "$AT/data/disabled_pkgs.tmp" "$AT/data/disabled_pkgs"
    printf 'package:%s\n' "\$pkg" >> "$AT/data/enabled_pkgs"
fi
MS
cat > "\$MOCK_BIN/am" <<'MS'
#!/bin/bash
exit 0
MS
chmod +x "\$MOCK_BIN/getprop" "\$MOCK_BIN/setprop" "\$MOCK_BIN/settings" "\$MOCK_BIN/wm" "\$MOCK_BIN/pm" "\$MOCK_BIN/am"
PATH="\$MOCK_BIN:\$PATH" /bin/bash -c "\$last"
EOF
chmod +x "$AT/bin/waydroid" "$AT/bin/lxc-info" "$AT/bin/lxc-attach"

sed -e "s#^STATE=.*#STATE=$AT/state#" \
    -e "s#^APP_DIR=.*#APP_DIR=$SRC_ROOT#" \
    -e "s#^SSH_HOME_OVERRIDE=.*#SSH_HOME_OVERRIDE=$AT/home#" \
    -e "s#^WAYDROID_LXC_DIR=.*#WAYDROID_LXC_DIR=$AT/lxc#" \
    -e "s#^WAYDROID_CFG_FILE=.*#WAYDROID_CFG_FILE=$AT/wd/waydroid.cfg#" \
    -e "s#^WAYDROID_BASE_PROP_FILE=.*#WAYDROID_BASE_PROP_FILE=$AT/wd/waydroid_base.prop#" \
    -e "s#^WAYDROID_LOCK=.*#WAYDROID_LOCK=$AT/wd.lock#" \
    -e "s#^WAYDROID_AWAKE=.*#WAYDROID_AWAKE=$AT/wd.awake#" \
    -e "s#install -d \"\$STATE\"#mkdir -p \"\$STATE\"#" \
    -e "s#PTH_USER_HOME#HOME#g" \
    "$SRC_ROOT/pi5-touch-home-root" > "$AT/rt"
# Az android_tune_run-ban a SUDO_USER/USER és /data/.pth-tuned helyett a tesztmappát használjuk
sed -i "s#/data/\.pth-tuned#$AT/data/.pth-tuned#g" "$AT/rt"

U_CUR="$(id -un)"
TUNE_ENV=(
    "PATH=$AT/bin:$PATH"
    "PTH_USER_HOME=$AT/home"
    "PTH_WAYDROID_CFG=$AT/wd/waydroid.cfg"
    "PTH_WAYDROID_BASE_PROP=$AT/wd/waydroid_base.prop"
)
env "${TUNE_ENV[@]}" bash "$AT/rt" android-tune "$U_CUR"
TUNE_RC=$?
if [ "$TUNE_RC" -eq 0 ] &&
   [ -f "$AT/state/waydroid-tuned" ] &&
   [ -f "$AT/data/.pth-tuned" ] &&
   grep -q 'ro.sf.lcd_density=246' "$AT/wd/waydroid_base.prop" &&
   grep -q 'persist.sys.locale=hu-HU' "$AT/wd/waydroid_base.prop" &&
   grep -q 'persist.waydroid.multi_windows=false' "$AT/wd/waydroid_base.prop" &&
   grep -q 'persist.waydroid.no_background_subsurface=true' "$AT/wd/waydroid_base.prop" &&
   grep -q 'persist.sys.locale = hu-HU' "$AT/wd/waydroid.cfg" &&
   grep -q 'persist.waydroid.multi_windows = false' "$AT/wd/waydroid.cfg" &&
   grep -q 'persist.waydroid.no_background_subsurface = true' "$AT/wd/waydroid.cfg" &&
   [ "$(cat "$AT/data/persist_sys_locale")" = "hu-HU" ] &&
   [ "$(cat "$AT/data/system_locales")" = "hu-HU" ] &&
   [ "$(cat "$AT/data/display_size_forced")" = "null" ] &&
   [ "$(cat "$AT/data/density")" = "246" ] &&
   [ "$(cat "$AT/data/window_animation_scale")" = "0.5" ] &&
   grep -q 'package:com.google.android.googlequicksearchbox' "$AT/data/disabled_pkgs" &&
   grep -q 'package:com.android.deskclock' "$AT/data/enabled_pkgs"; then
    ok "android-tune friss adatkönyvtáron (246 dpi, hu-HU, multi_windows=false, 0.5x anim, takarítás)"
else
    bad "android-tune friss adatkönyvtáron (rc=$TUNE_RC)"
fi

# Idempotencia: 2. futásnál ne legyen új ops.log művelet
: > "$AT/data/ops.log"
env "${TUNE_ENV[@]}" bash "$AT/rt" android-tune "$U_CUR"
if [ ! -s "$AT/data/ops.log" ]; then
    ok "android-tune idempotens (2. futás nem módosított semmit)"
else
    bad "android-tune nem idempotens: $(cat "$AT/data/ops.log")"
fi

# Play Áruház visszaállítja a Google keresőt -> android-tune újra letiltja
printf 'package:com.google.android.googlequicksearchbox\n' >> "$AT/data/enabled_pkgs"
grep -vx 'package:com.google.android.googlequicksearchbox' "$AT/data/disabled_pkgs" > "$AT/data/disabled_pkgs.tmp" || true
mv "$AT/data/disabled_pkgs.tmp" "$AT/data/disabled_pkgs"
env "${TUNE_ENV[@]}" bash "$AT/rt" android-tune "$U_CUR"
if grep -q 'pm disable com.google.android.googlequicksearchbox' "$AT/data/ops.log" &&
   grep -q 'package:com.google.android.googlequicksearchbox' "$AT/data/disabled_pkgs"; then
    ok "android-tune visszaállítja a Play Áruház által visszakapcsolt app tiltását"
else
    bad "android-tune nem tiltotta újra a visszakapcsolt appot"
fi

echo "== 6. Közös Waydroid zár, ébresztési jelző és timeout (pi5-touch-home-root homokozó) =="
LK="$T/lock"
mkdir -p "$LK/bin" "$LK/state" "$LK/home"
echo RUNNING > "$LK/st"; echo 1 > "$LK/boot"; echo 1 > "$LK/playing_rc"; : > "$LK/ops"
cat > "$LK/bin/lxc-info" <<EOF
#!/bin/sh
cat "$LK/st"
EOF
cat > "$LK/bin/lxc-freeze" <<EOF
#!/bin/sh
echo FROZEN > "$LK/st"; echo freeze >> "$LK/ops"
EOF
cat > "$LK/bin/lxc-unfreeze" <<EOF
#!/bin/sh
echo RUNNING > "$LK/st"; echo unfreeze >> "$LK/ops"
EOF
cat > "$LK/bin/lxc-attach" <<EOF
#!/bin/bash
last=""
for a in "\$@"; do last="\$a"; done
[ "\$last" = "sys.boot_completed" ] && { cat "$LK/boot"; exit 0; }
case "\$last" in *"dumpsys audio"*) exit "\$(cat "$LK/playing_rc")" ;; esac
echo attach >> "$LK/ops"
[ -f "$LK/wake_on_attach" ] && : > "$LK/wd.awake"
exit 0
EOF
chmod +x "$LK/bin/"*
sed -e "s#^STATE=.*#STATE=$LK/state#" \
    -e "s#^APP_DIR=.*#APP_DIR=$SRC_ROOT#" \
    -e "s#^SSH_HOME_OVERRIDE=.*#SSH_HOME_OVERRIDE=$LK/home#" \
    -e "s#^WAYDROID_LXC_DIR=.*#WAYDROID_LXC_DIR=$LK/lxc#" \
    -e "s#^WAYDROID_LOCK=.*#WAYDROID_LOCK=$LK/wd.lock#" \
    -e "s#^WAYDROID_AWAKE=.*#WAYDROID_AWAKE=$LK/wd.awake#" \
    -e "s#^WAYDROID_INPUT_PAT=.*#WAYDROID_INPUT_PAT=pth-test-no-such-daemon#" \
    "$SRC_ROOT/pi5-touch-home-root" > "$LK/rt"
lkrun() { env -u SUDO_USER PATH="$LK/bin:$PATH" bash "$LK/rt" "$@" >/dev/null 2>&1; }

lkrun waydroid-freeze; rc=$?
# shellcheck disable=SC2015  # az ok/bad/st= ág nem bukhat el, így az A && B || C itt if-then-else
[ "$rc" -eq 0 ] && [ "$(cat "$LK/st")" = FROZEN ] && ok "waydroid-freeze tétlen Androidnál fagyaszt" || bad "waydroid-freeze rc=$rc st=$(cat "$LK/st")"
lkrun waydroid-unfreeze; rc=$?
# shellcheck disable=SC2015  # az ok/bad/st= ág nem bukhat el, így az A && B || C itt if-then-else
[ "$rc" -eq 0 ] && [ "$(cat "$LK/st")" = RUNNING ] && [ -f "$LK/wd.awake" ] \
    && ok "waydroid-unfreeze ébreszt és frissíti az ébresztési jelzőt" || bad "waydroid-unfreeze rc=$rc"
lkrun waydroid-freeze; rc=$?
# shellcheck disable=SC2015  # az ok/bad/st= ág nem bukhat el, így az A && B || C itt if-then-else
[ "$rc" -eq 75 ] && [ "$(cat "$LK/st")" = RUNNING ] && ok "frissen ébredt / induló Androidot nem fagyaszt (75)" || bad "friss ébredés után fagyasztott (rc=$rc)"
rm -f "$LK/wd.awake"; echo 0 > "$LK/playing_rc"
lkrun waydroid-freeze; rc=$?
# shellcheck disable=SC2015  # az ok/bad/st= ág nem bukhat el, így az A && B || C itt if-then-else
[ "$rc" -eq 75 ] && [ "$(cat "$LK/st")" = RUNNING ] && ok "lejátszás alatt nem fagyaszt (75)" || bad "lejátszás alatt fagyasztott (rc=$rc)"
echo 1 > "$LK/playing_rc"
if command -v flock >/dev/null 2>&1; then
    flock "$LK/wd.lock" sleep 3 &
    HOLD=$!
    sleep 0.3
    t_s=$(date +%s%N)
    lkrun waydroid-freeze; rc=$?
    t_ms=$(( ($(date +%s%N) - t_s) / 1000000 ))
    wait "$HOLD" 2>/dev/null
    # shellcheck disable=SC2015  # az ok/bad/st= ág nem bukhat el, így az A && B || C itt if-then-else
    [ "$rc" -eq 75 ] && [ "$(cat "$LK/st")" = RUNNING ] && [ "$t_ms" -lt 2000 ] \
        && ok "foglalt zárnál a fagyasztás nem vár és nem fagyaszt (${t_ms} ms)" || bad "foglalt zárnál rc=$rc, ${t_ms} ms"
else
    echo "  KIHAGYVA: flock nincs telepítve (a zár-teszt csak Linuxon fut)"
fi
# android-app-enable alvó Androidnál: feloldja, majd visszafagyasztja
echo FROZEN > "$LK/st"; : > "$LK/ops"; rm -f "$LK/wd.awake"
lkrun android-app-enable com.android.deskclock; rc=$?
# shellcheck disable=SC2015  # az ok/bad/st= ág nem bukhat el, így az A && B || C itt if-then-else
[ "$rc" -eq 0 ] && [ "$(cat "$LK/st")" = FROZEN ] && grep -q unfreeze "$LK/ops" && grep -q attach "$LK/ops" \
    && ok "android-app-enable alvó Androidnál: ébreszt, művel, visszafagyaszt" || bad "android-app-enable rc=$rc ops=$(tr '\n' ' ' < "$LK/ops")"
# ...de ha közben app indult (ébresztési jelző), nem fagyaszt vissza
echo FROZEN > "$LK/st"; : > "$LK/ops"; : > "$LK/wake_on_attach"
lkrun android-app-enable com.android.deskclock; rc=$?
rm -f "$LK/wake_on_attach"
# shellcheck disable=SC2015  # az ok/bad/st= ág nem bukhat el, így az A && B || C itt if-then-else
[ "$rc" -eq 0 ] && [ "$(cat "$LK/st")" = RUNNING ] && ! grep -qx freeze "$LK/ops" \
    && ok "közben indult appnál nincs visszafagyasztás" || bad "közben indult appot visszafagyasztott (st=$(cat "$LK/st"))"
# android-window launch hibaágon (nem betöltött Android) nem hagyja feloldva az alvó konténert
echo FROZEN > "$LK/st"; echo 0 > "$LK/boot"; rm -f "$LK/wd.awake"
lkrun android-window launch com.android.vending landscape 1280 607; rc=$?
echo 1 > "$LK/boot"
# shellcheck disable=SC2015  # az ok/bad/st= ág nem bukhat el, így az A && B || C itt if-then-else
[ "$rc" -ne 0 ] && [ "$(cat "$LK/st")" = FROZEN ] && ok "android-window hibaágon visszafagyaszt" || bad "android-window hibaág rc=$rc st=$(cat "$LK/st")"
# Sikeres launch: ébresztési jelző (az alvásfigyelő ne fagyassza le az induló appot)
echo RUNNING > "$LK/st"; rm -f "$LK/wd.awake"
lkrun android-window launch com.android.vending landscape 1280 607; rc=$?
# shellcheck disable=SC2015  # az ok/bad/st= ág nem bukhat el, így az A && B || C itt if-then-else
[ "$rc" -eq 0 ] && [ -f "$LK/wd.awake" ] && ok "android-window launch frissíti az ébresztési jelzőt" || bad "android-window launch rc=$rc"
# Minden root lxc-attach / freeze / unfreeze / info timeout keretben fut
NAKED="$(grep -nE '(^|[^-_a-z])lxc-(attach|freeze|unfreeze|info)( |$)' "$SRC_ROOT/pi5-touch-home-root" \
    | grep -vE '^[0-9]+:[[:space:]]*#' | grep -vE 'wd_lxc lxc-|timeout -k [0-9]+ [0-9]+ lxc-|command -v lxc-info' || true)"
# shellcheck disable=SC2015  # az ok/bad/st= ág nem bukhat el, így az A && B || C itt if-then-else
[ -z "$NAKED" ] && ok "minden root lxc hívás timeout keretben (wd_lxc / timeout -k)" || bad "timeout nélküli lxc hívás: $NAKED"

echo
echo "Eredmény: $PASS OK, $FAIL HIBA"
[ "$FAIL" -eq 0 ]
