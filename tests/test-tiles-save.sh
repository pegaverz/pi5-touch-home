#!/bin/bash
# Csempék gyors egymás utáni mentése (6.3) – root és kijelző NÉLKÜL.
#   bash tests/test-tiles-save.sh
# A valódi TilesManager._save_and_sync-et hívja gyors Fel / Le / Törlés sorozattal; a
# root `tiles-sync` helyén egy lassú hamis parancs áll, amely a lemezről olvassa a
# settings.json-t (mint a root segéd). Ellenőrzi: nincs párhuzamos szinkron, nincs
# elveszett vagy összekevert állapot (a lemezen és az utolsó szinkronban a végső
# sorrend), a felirat a legutolsó műveleté, és a régebbi pillanatkép nem írja felül
# az újabbat (közben más beállítás is mentődik a fő szálon).
set -u
D="$(cd "$(dirname "$0")" && pwd)"
if [ -f "$D/src/tiles.py" ]; then SRC="$D/src"; else SRC="$(cd "$D/../src" && pwd)"; fi
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT

env -u PTH_TEST -u LABWC_PID HOME="$T" timeout 120 python3 - "$SRC" "$T" <<'PY'
import copy, json, os, sys, threading, time
src, tmp = sys.argv[1:3]
sys.path.insert(0, src)
import gi
gi.require_version("GLib", "2.0")
from gi.repository import GLib
import settings as S
import tiles

fails = []
def ok(cond, msg):
    print(("   ✓ " if cond else "   ✗ ") + msg)
    if not cond:
        fails.append(msg)

path = S.settings_path()
os.makedirs(os.path.dirname(path), exist_ok=True)

print("== 1. Pillanatkép-sorrend: régebbi nem írja felül az újabbat")
a = S.snapshot({"v": "régi"})
b = S.snapshot({"v": "új"})
ok(S.write_snapshot(b) is True, "az újabb kiírva")
ok(S.write_snapshot(a) is False, "a régebbi (késve érkező) kihagyva")
ok(json.load(open(path))["v"] == "új", "a lemezen az újabb állapot")

print("== 2. 40 gyors Fel / Le / Törlés + közbeni más mentés")
cfg = S.defaults(os.path.join(tmp, "nincs-config.txt"))
cfg["tiles"] = [{"id": f"t{i}", "name": f"Csempe {i}", "type": "webapp",
                 "url": f"https://example.org/{i}", "enabled": True} for i in range(12)]
S.save(cfg)

state = {"running": 0, "max": 0, "runs": 0, "seen": []}
lock = threading.Lock()

class FakeM:
    SETTINGS = cfg
    DISPLAY_SCRIPT = "/nincs/display.py"
    def root_cmd(self, *a):
        return ["fake-root", *a]
    def run(self, cmd, timeout=10):
        if cmd[:2] == ["fake-root", "tiles-sync"]:
            with lock:
                state["running"] += 1
                state["max"] = max(state["max"], state["running"])
                state["runs"] += 1
            disk = json.load(open(path))            # a root segéd is a lemezről olvas
            time.sleep(0.06)
            with lock:
                state["seen"].append([t["id"] for t in disk["tiles"]])
                state["running"] -= 1
        return 0, "", ""

class FakeLbl:
    text = ""
    def set_label(self, s):
        self.text = s

class FakeApp:
    reloads = 0
    def reload_tiles(self):
        self.reloads += 1

mgr = tiles.TilesManager.__new__(tiles.TilesManager)
mgr.m, mgr.app, mgr._save_gen = FakeM(), FakeApp(), 0
lbl = FakeLbl()
loop = GLib.MainLoop()
main_thread = threading.current_thread()
ops = []

def step(i=[0]):
    assert threading.current_thread() is main_thread
    t = cfg["tiles"]
    k = i[0]
    if k < 40:
        if k % 7 == 6 and len(t) > 3:
            removed = t.pop(k % len(t))
            msg = f"Eltávolítva: {removed['name']}"
        else:
            x = k % (len(t) - 1)
            t[x], t[x + 1] = t[x + 1], t[x]
            msg = "Sorrend mentve"
        if k == 20:
            # közben a fő szálon más beállítás is szinkron mentődik
            cfg["timezone"] = "Europe/Budapest"
            S.save(cfg)
        ops.append(msg)
        mgr._save_and_sync(f"{msg} #{k}", status_lbl=lbl)
        i[0] += 1
        return True                     # következő koppintás 15 ms múlva
    return False

GLib.timeout_add(15, step)

def finish():
    if (len(ops) == 40 and state["running"] == 0 and tiles._SYNC_WORKER._q.empty()
            and "szinkronizálás" not in lbl.text):
        loop.quit()
        return False
    return True
GLib.timeout_add(100, finish)
GLib.timeout_add_seconds(60, loop.quit)
loop.run()

final = [t["id"] for t in cfg["tiles"]]
disk = json.load(open(path))
ok(state["max"] == 1, f"egyszerre legfeljebb 1 tiles-sync fut (max: {state['max']})")
ok(1 <= state["runs"] < 40, f"a felgyűlt kérések összevonva ({state['runs']} szinkron 40 műveletre)")
ok([t["id"] for t in disk["tiles"]] == final, "a lemezen a végső csempesorrend (nincs elveszett / összekevert állapot)")
ok(disk.get("timezone") == "Europe/Budapest", "a közbeni más mentés sem veszett el")
ok(state["seen"] and state["seen"][-1] == final, "az utolsó root szinkron a végső állapotot látta")
ok(lbl.text.startswith(f"{ops[-1]} #39 · "), f"a felirat a legutolsó műveleté: {lbl.text!r}")
ok(mgr.app.reloads == 40, "minden koppintásnál azonnal frissült a kezdőlap (fő szál)")
sys.exit(1 if fails else 0)
PY
RC=$?
echo
if [ "$RC" = 0 ]; then echo "test-tiles-save: minden rendben"; else echo "test-tiles-save: HIBA"; fi
exit "$RC"
