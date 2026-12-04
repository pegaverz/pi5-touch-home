#!/bin/bash
# A közös config.txt / cmdline.txt kezelő (src/pth_fwcfg.py) próbája – root NÉLKÜL,
# csak ideiglenes fájlokon. Fő szabály: az usb_max_current_enable=1 SOHA nem tűnhet el.
#   bash tests/test-fwcfg.sh
set -u
D="$(cd "$(dirname "$0")" && pwd)"
MOD="$D/src/pth_fwcfg.py"
[ -f "$MOD" ] || MOD="$D/../src/pth_fwcfg.py"
[ -f "$MOD" ] || { echo "nincs pth_fwcfg.py"; exit 2; }
T="${TMPDIR:-/tmp}/pth-fwcfg-test.$$"
rm -rf "$T"; mkdir -p "$T"
trap 'rm -rf "$T"' EXIT
export PTH_FWCFG_LOCK="$T/lock"

python3 - "$MOD" "$T" <<'PY'
import importlib.util, os, subprocess, sys
mod_path, T = sys.argv[1], sys.argv[2]
spec = importlib.util.spec_from_file_location("pth_fwcfg", mod_path)
fw = importlib.util.module_from_spec(spec); spec.loader.exec_module(fw)

FAIL = 0
def check(cond, msg):
    global FAIL
    print(("   ✓ " if cond else "   ✗ ") + msg)
    if not cond:
        FAIL = 1

def put(name, data):
    p = os.path.join(T, name)
    for suf in ("", fw.ORIG_SUFFIX, fw.BACKUP_SUFFIX, fw.TMP_SUFFIX):
        try: os.unlink(p + suf)
        except FileNotFoundError: pass
    with open(p, "wb") as f: f.write(data.encode())
    return p

def get(p):
    with open(p, "rb") as f: return f.read().decode()

def cli(*args):
    r = subprocess.run([sys.executable, mod_path] + list(args), capture_output=True, text=True)
    return r.returncode, r.stdout.strip(), r.stderr.strip()

def usb_ok(p):
    return fw.usb_status(get(p)) == "effective"

# A Pi-n élőben látott szerkezet (tryboot + modellszekciók + utolsó [all])
PI_REAL = ("[all]\nos_prefix=current/\n[tryboot]\nos_prefix=new/\n[all]\narm_64bit=1\n"
           "dtoverlay=dwc2\n[pi4]\nmax_framebuffers=2\n[cm4]\ndtoverlay=dwc2,dr_mode=host\n"
           "[all]\nusb_max_current_enable=1\narm_freq=2400\n")

print("--- usb-status: szekciók")
cases = [
    ("utolsó [all]", PI_REAL, "effective"),
    ("szekciófej nélkül", "arm_freq=2000\nusb_max_current_enable=1\n", "effective"),
    ("[pi5] szekció", "[all]\narm_freq=1\n[pi5]\nusb_max_current_enable=1\n", "effective"),
    ("csak [pi4] alatt", "[all]\narm_freq=1\n[pi4]\nusb_max_current_enable=1\n", "ineffective"),
    ("csak [cm4] alatt", "[cm4]\nusb_max_current_enable=1\n", "ineffective"),
    ("[tryboot] alatt", "[tryboot]\nusb_max_current_enable=1\n", "ineffective"),
    ("[pi4] után [HDMI:0]", "[pi4]\n[HDMI:0]\nusb_max_current_enable=1\n", "ineffective"),
    ("kikommentelt sor", "[all]\n#usb_max_current_enable=1\n", "missing"),
    ("sor végi megjegyzés", "[all]\nusb_max_current_enable=1  # DC-DC táp\n", "effective"),
    ("CRLF", "[all]\r\nusb_max_current_enable=1\r\n", "effective"),
    ("később =0 felülírja", "[all]\nusb_max_current_enable=1\nusb_max_current_enable=0\n", "ineffective"),
    ("hiányzik", "[all]\narm_freq=2000\n", "missing"),
    ("üres fájl", "", "missing"),
]
for name, txt, want in cases:
    got = fw.usb_status(txt)
    check(got == want, "%s → %s (várt: %s)" % (name, got, want))

print("--- ensure-usb (nem gyári táp): mindig érvényes helyre, semmit nem töröl")
ens = [
    ("[all] a végén", "[all]\narm_freq=2000\n", "[all]\narm_freq=2000\nusb_max_current_enable=1\n"),
    ("[pi4] a végén", "[all]\narm_freq=2000\n[pi4]\nx=1\n", "[all]\narm_freq=2000\n[pi4]\nx=1\n[all]\nusb_max_current_enable=1\n"),
    ("[cm4] a végén", "[all]\na=1\n[cm4]\ndtoverlay=dwc2\n", "[all]\na=1\n[cm4]\ndtoverlay=dwc2\n[all]\nusb_max_current_enable=1\n"),
    ("szekciófej nélkül", "arm_freq=2000\n", "arm_freq=2000\nusb_max_current_enable=1\n"),
    ("záró sortörés nélkül", "[all]\narm_freq=2000", "[all]\narm_freq=2000\nusb_max_current_enable=1\n"),
    ("CRLF + [pi4] a végén", "[all]\r\na=1\r\n[pi4]\r\nx=1\r\n", "[all]\r\na=1\r\n[pi4]\r\nx=1\r\n[all]\r\nusb_max_current_enable=1\r\n"),
    ("kikommentelt sor marad", "[all]\n#usb_max_current_enable=1\n", "[all]\n#usb_max_current_enable=1\nusb_max_current_enable=1\n"),
    ("csak [pi4] alatt volt", "[pi4]\nusb_max_current_enable=1\n", "[pi4]\nusb_max_current_enable=1\n[all]\nusb_max_current_enable=1\n"),
]
for name, txt, want in ens:
    p = put("config.txt", txt)
    rc, out, err = cli("ensure-usb", p)
    new = get(p)
    check(rc == 0 and out == "changed" and new == want and usb_ok(p),
          "%s (rc=%s %s %r)" % (name, rc, out, new))
    check(os.path.exists(p + fw.BACKUP_SUFFIX) and get(p + fw.BACKUP_SUFFIX) == txt, name + ": mentés = előző tartalom")
    check(os.path.exists(p + fw.ORIG_SUFFIX) and get(p + fw.ORIG_SUFFIX) == txt, name + ": .pi5-touch-home-orig")
    check(not os.path.exists(p + fw.TMP_SUFFIX), name + ": nem maradt ideiglenes fájl")
p = put("config.txt", PI_REAL)
rc, out, _ = cli("ensure-usb", p)
check(rc == 0 and out == "unchanged" and get(p) == PI_REAL and not os.path.exists(p + fw.BACKUP_SUFFIX),
      "már érvényes → nem ír, nincs mentés sem")

print("--- set (órajel): az usb sor minden esetben megmarad")
sets = [
    ("utolsó [all], csere helyben", PI_REAL, ["arm_freq=2100"],
     PI_REAL.replace("arm_freq=2400", "arm_freq=2100")),
    ("új kulcs, [pi4] a végén", "[all]\nusb_max_current_enable=1\n[pi4]\narm_freq=1500\n", ["arm_freq=2100"],
     "[all]\nusb_max_current_enable=1\n[pi4]\narm_freq=1500\n[all]\narm_freq=2100\n"),
    ("új kulcs, [cm4] a végén", "usb_max_current_enable=1\n[cm4]\nx=1\n", ["v3d_freq=1010"],
     "usb_max_current_enable=1\n[cm4]\nx=1\n[all]\nv3d_freq=1010\n"),
    ("szekciófej nélkül", "usb_max_current_enable=1\narm_freq=2000\n", ["arm_freq=2100", "over_voltage_delta=12500"],
     "usb_max_current_enable=1\narm_freq=2100\nover_voltage_delta=12500\n"),
    ("törlés (üres érték)", "[all]\nusb_max_current_enable=1\nover_voltage_delta=25000\n", ["over_voltage_delta="],
     "[all]\nusb_max_current_enable=1\n"),
    ("[pi4] értéke érintetlen", "[pi4]\narm_freq=1500\n[all]\narm_freq=2000\nusb_max_current_enable=1\n", ["arm_freq="],
     "[pi4]\narm_freq=1500\n[all]\nusb_max_current_enable=1\n"),
    ("CRLF megmarad", "[all]\r\narm_freq=2000\r\n[pi4]\r\nx=1\r\n[all]\r\nusb_max_current_enable=1\r\n", ["arm_freq=2100"],
     "[all]\r\narm_freq=2100\r\n[pi4]\r\nx=1\r\n[all]\r\nusb_max_current_enable=1\r\n"),
    ("kommentes sor megmarad", "# Pi config\n[all]\n# arm_freq=9999\narm_freq=2000 # bevált\nusb_max_current_enable=1\n", ["arm_freq=2100"],
     "# Pi config\n[all]\n# arm_freq=9999\narm_freq=2100\nusb_max_current_enable=1\n"),
    ("[pi5] felülírást is követi", "[all]\narm_freq=2000\nusb_max_current_enable=1\n[pi5]\narm_freq=1800\n", ["arm_freq=2100"],
     "[all]\nusb_max_current_enable=1\n[pi5]\narm_freq=2100\n"),
]
for name, txt, specs, want in sets:
    p = put("config.txt", txt)
    rc, out, err = cli("set", p, *specs)
    new = get(p)
    check(rc == 0 and new == want, "%s (rc=%s %s %r %s)" % (name, rc, out, new, err))
    check(fw._usb_lines(txt) == fw._usb_lines(new) and fw.usb_status(new) == fw.usb_status(txt), name + ": usb sor változatlan")
    for s in specs:
        k, v = s.split("=", 1)
        check((fw.effective_value(new, k) or "") == v, "%s: %s érvényes értéke %r" % (name, k, v))
p = put("config.txt", PI_REAL)
rc, out, _ = cli("set", p, "arm_freq=2400")
check(rc == 0 and out == "unchanged" and get(p) == PI_REAL, "azonos érték → nem ír")
rc, _, _ = cli("set", p, "usb_max_current_enable=0")
check(rc == 64 and get(p) == PI_REAL, "usb_max_current_enable a set-tel nem írható (rc=64)")
rc, _, _ = cli("set", p, "arm_freq=2100;reboot")
check(rc == 64 and get(p) == PI_REAL, "rossz érték elutasítva")
check(fw.effective_value(get(p), "arm_freq") == "2400", "get: arm_freq=2400 (utolsó [all])")

print("--- őr: hibás átalakítás nem kerülhet a lemezre")
p = put("config.txt", PI_REAL)
for name, tr in [
    ("usb sor törlése", lambda t: t.replace("usb_max_current_enable=1\n", "")),
    ("usb sor [pi4] alá tolása", lambda t: t.replace("[all]\nusb_max_current_enable=1\n", "[pi4]\nusb_max_current_enable=1\n")),
    ("usb sor kikommentelése", lambda t: t.replace("usb_max_current_enable=1", "#usb_max_current_enable=1")),
    ("=0 hozzáfűzése", lambda t: t + "usb_max_current_enable=0\n"),
    ("üres fájl", lambda t: ""),
]:
    try:
        fw.safe_rewrite(p, tr)
        ok = False
    except fw.FwCfgError:
        ok = True
    check(ok and get(p) == PI_REAL and not os.path.exists(p + fw.TMP_SUFFIX)
          and not os.path.exists(p + fw.BACKUP_SUFFIX), name + " → elutasítva, a fájl érintetlen")

print("--- mentés: az eredeti csak egyszer")
p = put("config.txt", "[all]\narm_freq=2000\nusb_max_current_enable=1\n")
cli("set", p, "arm_freq=2100"); cli("set", p, "arm_freq=2200")
check(get(p + fw.ORIG_SUFFIX) == "[all]\narm_freq=2000\nusb_max_current_enable=1\n", ".pi5-touch-home-orig = legelső tartalom")
check(get(p + fw.BACKUP_SUFFIX) == "[all]\narm_freq=2100\nusb_max_current_enable=1\n", ".pi5-touch-home-backup = előző változat")
rc, _, err = cli("set", os.path.join(T, "nincs.txt"), "arm_freq=1")
check(rc == 2, "nem létező fájl → rc=2")

print("--- cmdline.txt")
c = [
    ("hozzáfűzés", "console=tty1 root=LABEL=writable rootwait\n", "console=tty1 root=LABEL=writable rootwait consoleblank=0\n", "changed"),
    ("sortörés nélkül", " cfg80211.ieee80211_regdom=HU ds=nocloud;i=x", " cfg80211.ieee80211_regdom=HU ds=nocloud;i=x consoleblank=0", "changed"),
    ("CRLF", "console=tty1 rootwait\r\n", "console=tty1 rootwait consoleblank=0\r\n", "changed"),
    ("már benne van", "console=tty1 consoleblank=0 rootwait\n", "console=tty1 consoleblank=0 rootwait\n", "unchanged"),
]
for name, txt, want, st in c:
    p = put("cmdline.txt", txt)
    rc, out, err = cli("cmdline-add", p, "consoleblank=0")
    check(rc == 0 and out == st and get(p) == want, "%s (rc=%s %s %r)" % (name, rc, out, get(p)))
    if st == "changed":
        check(get(p + fw.BACKUP_SUFFIX) == txt, name + ": mentés")
p = put("cmdline.txt", "console=tty1\nroot=x\n")
rc, _, _ = cli("cmdline-add", p, "consoleblank=0")
check(rc == 2 and get(p) == "console=tty1\nroot=x\n", "többsoros cmdline.txt → nem módosítja")
p = put("cmdline.txt", "\n")
rc, _, _ = cli("cmdline-add", p, "consoleblank=0")
check(rc == 2 and get(p) == "\n", "üres cmdline.txt → nem módosítja")
rc, _, _ = cli("cmdline-add", p, "a b")
check(rc == 64, "rossz kapcsoló → rc=64")

print("--- settings.py: táptípus felismerés a közös logikával")
src_dir = os.path.dirname(mod_path)
sys.path.insert(0, src_dir)
try:
    import settings
    for name, txt, want in [("utolsó [all]", PI_REAL, "non_official"),
                            ("csak [pi4]", "[pi4]\nusb_max_current_enable=1\n", "official"),
                            ("nincs", "[all]\narm_freq=1\n", "official")]:
        p = put("config.txt", txt)
        got = settings.detect_power_supply(p)
        check(got == want, "%s → %s" % (name, got))
except ImportError as e:
    print("   (settings.py nem importálható: %s – kihagyva)" % e)

print()
print("MINDEN RENDBEN" if FAIL == 0 else "VOLT HIBA")
sys.exit(FAIL)
PY
