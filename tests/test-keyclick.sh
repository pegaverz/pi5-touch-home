#!/bin/bash
# Billentyűhang (keyclick) homokozó teszt – root és hang NÉLKÜL (hamis pacat / pactl),
# saját D-Bus munkamenetben (a figyelő nem a valódi buszon fut).
#   bash tests/test-keyclick.sh
# Ellenőrzi (6.2): a latencies_ms korlátos, a FeedbackKeyMonitor.stop() a saját
# kontextusán leáll, a SinkWatcher / AudioMonitor stop() leállítja a pactl subscribe-ot,
# a ClickMixer kimenetváltás közben sem áll le (zárkezelés), a próbakattanás nem blokkol.
set -u
[ -n "${PTH_PROBE:-}" ] || exec python3 "$(dirname "$0")/probe.py" -- bash "$0" "$@"
D="$(cd "$(dirname "$0")" && pwd)"
if [ -f "$D/src/keyclick.py" ]; then SRC="$D/src"; else SRC="$(cd "$D/../src" && pwd)"; fi
MEM="$D/keyclick-mem.py"
FAIL=0
check() { if eval "$1"; then echo "   ✓ $2"; else echo "   ✗ $2"; FAIL=1; fi; }

command -v dbus-run-session >/dev/null || { echo "dbus-run-session hiányzik"; exit 1; }

echo "== 1. 2000 gombnyomás a FeedbackKeyMonitor szűrőjén át, majd leállítás"
OUT="$(timeout 150 dbus-run-session -- python3 "$MEM" "$SRC" 2000 2>/dev/null | grep '^KEYCLICK_MEM: ' | sed 's/^KEYCLICK_MEM: //')"
echo "   $OUT"
j() { python3 -c 'import json,sys; print(json.loads(sys.argv[1])[sys.argv[2]])' "$OUT" "$1" 2>/dev/null; }
check "[ -n '$OUT' ]" "a mérés lefutott"
check "[ \"\$(j pressed)\" = 2000 ] && [ \"\$(j played)\" = 2000 ]" "mind a 2000 gombnyomás érzékelve és kikeverve (idegen app / felengedés nem)"
check "[ \"\$(j latencies_len)\" -le 256 ]" "latencies_ms korlátos (≤ 256 elem, most: $(j latencies_len))"
check "[ \"\$(j monitor_thread_alive_after_stop)\" = False ]" "FeedbackKeyMonitor.stop() után a figyelő szál kilépett"
check "python3 -c 'import sys; sys.exit(0 if float(sys.argv[1]) < 1.0 else 1)' \"\$(j monitor_stop_s)\"" "a stop() nem időtúllépéssel tér vissza ($(j monitor_stop_s) s)"
check "[ \"\$(j pactl_subscribe_before_stop)\" = 1 ] && [ \"\$(j pactl_subscribe_after_stop)\" = 0 ]" "SinkWatcher.stop() leállítja a pactl subscribe-ot"
check "[ \"\$(j mixer_thread_alive_after_close)\" = False ] && [ \"\$(j pacat_left_after_close)\" = 0 ]" "ClickMixer.close(): a keverő szál és a pacat is leáll"

echo "== 2. Keverő: kimenetváltás gépelés közben, benchmark lista, próbakattanás, AudioMonitor"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin"
cat > "$T/bin/pacat" <<EOF
#!/bin/sh
for a in "\$@"; do case "\$a" in --device=*) echo "\${a#--device=}" >> "$T/pacat.log" ;; esac; done
exec cat > /dev/null
EOF
cat > "$T/bin/pactl" <<'EOF'
#!/bin/sh
case "$1" in
  get-default-sink) echo alsa_output.fake-hdmi ;;
  list) printf '1\talsa_output.fake-hdmi\tPipeWire\ts16le\tRUNNING\n' ;;
  subscribe) exec sleep 3600 ;;
esac
EOF
printf '#!/bin/sh\nexit 0\n' > "$T/bin/bluetoothctl"
printf '#!/bin/sh\nexit 0\n' > "$T/bin/wpctl"
chmod +x "$T/bin/"*
PATH="$T/bin:$PATH" HOME="$T" timeout 60 python3 - "$SRC" "$T" <<'PY'
import os, sys, threading, time
src, tmp = sys.argv[1:3]
sys.path.insert(0, src)
import keyclick, audio

fails = []
def ok(cond, msg):
    print(("   ✓ " if cond else "   ✗ ") + msg)
    if not cond:
        fails.append(msg)

def kids(name):
    me = str(os.getpid()); n = 0
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            st = open(f"/proc/{pid}/stat").read()
        except OSError:
            continue
        if st[st.rindex(")") + 2:].split()[1] == me and st[st.index("(") + 1:st.rindex(")")] == name:
            n += 1
    return n

# 2a. Kimenetváltás (SinkWatcher / démon szál) gépelés közben: a keverő szál nem halhat meg
m = keyclick.ClickMixer(keep_open_idle=1.0)
m.set_open(True)
stop = threading.Event()
def switcher():
    i = 0
    while not stop.is_set():
        m.set_target_sink("bluez_output.fake" if i % 2 else "alsa_output.fake-hdmi")
        i += 1
        time.sleep(0.003)
th = threading.Thread(target=switcher); th.start()
for _ in range(300):
    m.trigger(10)
    time.sleep(0.004)
stop.set(); th.join()
m.set_target_sink("bluez_output.fake")
time.sleep(0.4)
alive = m._thread.is_alive()
ok(alive, "a keverő szál él 300 kattanás + gyors BT ↔ HDMI váltogatás után")
time.sleep(0.4)
ok(m.played_count == 300, f"minden kattanás kikeverve ({m.played_count}/300)")
log = open(os.path.join(tmp, "pacat.log")).read().split()
ok(log and log[-1] == "bluez_output.fake", "a pacat stream az utolsó célra (BT) nyílt újra")
m.close()
ok(not m._thread.is_alive() and kids("cat") == 0, "close(): szál és pacat leállt")

# 2b. Benchmark mód: a lista gyűlik, de korlátos; a démon módban nem gyűlik
mb = keyclick.ClickMixer(keep_open_idle=1.0)
mb.set_open(True)
for _ in range(400):
    mb.trigger(10)
time.sleep(0.5)
ok(len(mb.latencies_ms) == keyclick.LATENCY_KEEP == 256, f"benchmark: a lista az utolsó 256 értéket tartja ({len(mb.latencies_ms)})")
mb.close()
md = keyclick.ClickMixer(keep_open_idle=1.0, track_latency=False)
md.set_open(True)
for _ in range(50):
    md.trigger(10)
time.sleep(0.3)
ok(len(md.latencies_ms) == 0 and md.played_count == 50, "démon mód: nem gyűjt késést, de minden kattanás szól")
md.close()

# 2c. Próbakattanás: azonnal visszatér (pactl + beállításolvasás háttérszálon)
t0 = time.monotonic()
r = keyclick.play_click(20)
dt = time.monotonic() - t0
ok(r is True and dt < 0.05, f"play_click() nem blokkol ({dt * 1000:.1f} ms)")
ok(keyclick.play_click(20, wait=True) is True, "play_click(wait=True) (parancssor) lefut")

# 2d. AudioMonitor (launcher) stop(): a pactl subscribe leáll
am = audio.AudioMonitor(get_auto_switch=lambda: False)
for _ in range(60):
    if kids("sleep"):
        break
    time.sleep(0.05)
before = kids("sleep")
t0 = time.monotonic()
am.stop()
dt = time.monotonic() - t0
time.sleep(0.1)
ok(before == 1 and kids("sleep") == 0 and not am._thread.is_alive() and dt < 1.5,
   f"AudioMonitor.stop(): pactl subscribe {before} → {kids('sleep')}, szál leállt ({dt:.2f} s)")
sys.exit(1 if fails else 0)
PY
# shellcheck disable=SC2181  # a heredocos python3 kilépési kódja: az if mögé nem fér el olvashatóan
[ $? -eq 0 ] || FAIL=1

echo
if [ "$FAIL" = 0 ]; then echo "test-keyclick: minden rendben"; else echo "test-keyclick: HIBA"; fi
exit "$FAIL"
