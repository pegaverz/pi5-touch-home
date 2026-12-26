#!/bin/bash
# Pi5 Touch Home – teljesítménymérés a Pi-n.
# Nincs a CI-ben: a mért idők csak a Pi-n jelentenek valamit.
#
# Használat:
#   A Pi-n:   bash ~/.cache/pi5-touch-home-test/perf.sh [kimenet.md]
#   PC-ről:   PI=user@pi5.local bash tests/perf.sh [tests/out/perf-ELOTTE.md]
#
# Kapcsolók:
#   --no-renderers   csak az alapértelmezett GSK_RENDERER-rel mér (gyorsabb)
#   --renderers R..  pl. --renderers "ngl gl vulkan cairo"
set -euo pipefail
[ -n "${PTH_PROBE:-}" ] || [ -n "${PI:-}" ] || exec python3 "$(dirname "$0")/probe.py" --live -- bash "$0" "$@"

RENDERERS="${PTH_PERF_RENDERERS:-ngl gl vulkan cairo}"
DO_RENDERERS=1
OUT=""
while [ $# -gt 0 ]; do
    case "$1" in
        --no-renderers) DO_RENDERERS=0; shift ;;
        --renderers) RENDERERS="$2"; shift 2 ;;
        *) OUT="$1"; shift ;;
    esac
done

# Ha PC-ről hívjuk és van PI változó, futtassuk a Pi-n a feltöltött tesztmappából
if [ -n "${PI:-}" ] && [ ! -d /opt/pi5-touch-home ]; then
    REMOTE_OUT="/tmp/pth-perf-out.md"
    ARGS=""
    [ "$DO_RENDERERS" = 0 ] && ARGS="--no-renderers" || ARGS="--renderers \"$RENDERERS\""
    # shellcheck disable=SC2029  # szándékosan a helyi gépen bomlik ki (a változó a helyi beállítás)
    ssh "$PI" "bash ~/.cache/pi5-touch-home-test/perf.sh $ARGS $REMOTE_OUT"
    if [ -n "$OUT" ]; then
        mkdir -p "$(dirname "$OUT")"
        scp -q "$PI:$REMOTE_OUT" "$OUT"
        echo "Mentve: $OUT"
    else
        # shellcheck disable=SC2029  # szándékosan a helyi gépen bomlik ki (a változó a helyi beállítás)
        ssh "$PI" "cat $REMOTE_OUT"
    fi
    exit 0
fi

# A Pi-n futunk
T="$HOME/.cache/pi5-touch-home-test"
SRC_DIR="$T/src"
if [ ! -f "$SRC_DIR/launcher.py" ]; then
    SRC_DIR="/opt/pi5-touch-home"
fi

# Ha él a valódi wayland-0 munkamenet, azon mérünk (valós v3d GPU); különben headless fallback
USE_REAL=0
LIVE_SOCK="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/wayland-0"
if [ -S "$LIVE_SOCK" ]; then
    USE_REAL=1
fi

run_one_bench() {
    local renderer="$1"
    local logfile="$2"
    if [ "$USE_REAL" = 1 ]; then
        export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
        export WAYLAND_DISPLAY="wayland-0"
        local env_args=(
            "PTH_PERF=1"
            "PTH_PERF_BENCH=1"
            "PTH_SIZE=1280x720"
            "WAYLAND_DISPLAY=$WAYLAND_DISPLAY"
            "XDG_RUNTIME_DIR=$XDG_RUNTIME_DIR"
        )
        [ -f "$HOME/.config/pi5-touch-home/display.env" ] && {
            # shellcheck disable=SC1091
            set -a; . "$HOME/.config/pi5-touch-home/display.env"; set +a
        }
        if [ "$renderer" != "default" ]; then
            env_args+=("GSK_RENDERER=$renderer")
        fi
        timeout 90 env "${env_args[@]}" python3 "$SRC_DIR/launcher.py" > "$logfile" 2>&1 || true
    else
        # Headless fallback
        mkdir -p "$T/cfg" "$T/home/.config/pi5-touch-home" "$T/home/.cache/pi5-touch-home"
        [ -f "$T/cfg/rc.xml" ] || echo "<?xml version=\"1.0\"?><labwc_config/>" > "$T/cfg/rc.xml"
        echo "echo \$WAYLAND_DISPLAY > $T/perf-sock" > "$T/cfg/autostart"
        rm -f "$T/perf-sock"
        env -u WAYLAND_DISPLAY -u DISPLAY WLR_BACKENDS=headless WLR_RENDERER=pixman WLR_LIBINPUT_NO_DEVICES=1 \
            labwc -C "$T/cfg" > "$T/perf-labwc.log" 2>&1 &
        local lp=$!
        for _ in $(seq 60); do [ -s "$T/perf-sock" ] && break; sleep 0.1; done
        local wd
        wd="$(cat "$T/perf-sock" 2>/dev/null || true)"
        local rflag=()
        [ "$renderer" != "default" ] && rflag=("GSK_RENDERER=$renderer")
        timeout 90 env WAYLAND_DISPLAY="$wd" GSETTINGS_BACKEND=memory HOME="$T/home" \
            PTH_TPL="$T/tpl" PTH_TEST=1 PTH_PERF=1 PTH_PERF_BENCH=1 PTH_SIZE=1280x720 \
            "${rflag[@]}" python3 "$SRC_DIR/launcher.py" > "$logfile" 2>&1 || true
        kill "$lp" 2>/dev/null || true
        wait "$lp" 2>/dev/null || true
    fi
}

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

echo "Mérés indul (forrás: $SRC_DIR, mód: $([ "$USE_REAL" = 1 ] && echo 'valódi wayland-0' || echo 'headless'))..." >&2

# Alap (a launcher.py saját alapértelmezett GSK_RENDERER-jével)
run_one_bench "default" "$WORK/default.log"

if [ "$DO_RENDERERS" = 1 ]; then
    for r in $RENDERERS; do
        echo "  GSK_RENDERER=$r mérése..." >&2
        run_one_bench "$r" "$WORK/r_${r}.log"
    done
fi

# Systemd / boot adatok begyűjtése fájlokba
systemd-analyze > "$WORK/sa_time.txt" 2>&1 || true
systemd-analyze blame 2>/dev/null | head -n 15 > "$WORK/sa_blame.txt" || true
systemd-analyze critical-chain 2>/dev/null | head -n 20 > "$WORK/sa_chain.txt" || true
systemd-analyze critical-chain greetd.service 2>/dev/null | head -n 15 > "$WORK/sa_greetd.txt" || true

# Összesítő Markdown generálása Pythonnal
python3 - "$WORK" "$OUT" "$HOME/.cache/pi5-touch-home/boots.json" "$USE_REAL" "$SRC_DIR" "$RENDERERS" "$DO_RENDERERS" <<'PY'
import glob, json, os, statistics, sys

work, out_path, boots_path, use_real, src_dir, renderers_str, do_rend = sys.argv[1:8]

def read_txt(p):
    try:
        return open(p, encoding="utf-8", errors="replace").read().strip()
    except OSError:
        return ""

def parse_perf_log(p):
    txt = read_txt(p)
    res = None
    errors = []
    for ln in txt.splitlines():
        if ln.startswith("PERF_RESULT: "):
            try:
                res = json.loads(ln[len("PERF_RESULT: "):])
            except ValueError:
                pass
        elif any(k in ln for k in ("Traceback", "Error", "CRITICAL", "Segmentation", "core dumped", "WARNING")):
            errors.append(ln.strip())
    return res, errors, txt

def_res, def_err, _ = parse_perf_log(os.path.join(work, "default.log"))

lines = []
lines.append("# Pi5 Touch Home – Teljesítménymérés")
lines.append("")
lines.append(f"- **Gép:** `{os.uname().nodename}` (`{os.uname().machine}`)")
lines.append(f"- **Időpont:** {__import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
lines.append(f"- **Forrás:** `{src_dir}`")
lines.append(f"- **Megjelenítés:** {'valódi wayland-0 (v3d GPU)' if use_real == '1' else 'headless labwc (pixman)'}")
lines.append("")

# 1. Indulás
lines.append("## 1. Indulási idők")
lines.append("")
boots = []
try:
    boots = json.load(open(boots_path, encoding="utf-8"))
except (OSError, ValueError):
    pass
if boots:
    last = boots[-1]
    st = last.get("steps", {})
    lines.append(f"Utolsó rögzített boot (`{last.get('when', '?')}`):")
    lines.append("")
    lines.append("| Lépés | Idő a kernel indulásától (mp) |")
    lines.append("| --- | ---: |")
    if "greetd" in st:
        lines.append(f"| greetd indul | {st['greetd']} s |")
    if "labwc" in st:
        lines.append(f"| labwc indul | {st['labwc']} s |")
    if "launcher" in st:
        lines.append(f"| launcher indul | {st['launcher']} s |")
    if "launcher" in last:
        lines.append(f"| kezdőlap látszik | {last['launcher']} s |")
    lines.append("")

sa_time = read_txt(os.path.join(work, "sa_time.txt"))
lines.append("### `systemd-analyze`")
lines.append("```")
lines.append(sa_time or "(nincs adat)")
lines.append("```")
lines.append("")
lines.append("### `systemd-analyze blame` (első 15 sor)")
lines.append("```")
lines.append(read_txt(os.path.join(work, "sa_blame.txt")) or "(nincs adat)")
lines.append("```")
lines.append("")
lines.append("### `systemd-analyze critical-chain`")
lines.append("```")
lines.append(read_txt(os.path.join(work, "sa_chain.txt")) or "(nincs adat)")
lines.append("```")
lines.append("")
lines.append("### `systemd-analyze critical-chain greetd.service`")
lines.append("```")
lines.append(read_txt(os.path.join(work, "sa_greetd.txt")) or "(nincs adat)")
lines.append("```")
lines.append("")

# 2. Launcher belső időzítések
lines.append("## 2. Launcher belső időzítések (`PTH_PERF=1`)")
lines.append("")
if def_res:
    tm = def_res.get("timings", {})
    lines.append(f"Alap rajzolómotor: `{def_res.get('renderer', '?')}`")
    lines.append("")
    lines.append("| Szakasz | Idő (ms) |")
    lines.append("| --- | ---: |")
    labels = [
        ("import_gi_ms", "`gi` + GTK4 import"),
        ("import_modules_ms", "Belső Python modulok importja"),
        ("css_load_ms", "`STATIC_CSS` skálázás és betöltés"),
        ("build_home_ms", "Kezdőlap felépítése"),
        ("build_pages_ms", "Összes oldal felépítése"),
        ("activate_to_present_ms", "Indulástól `win.present()`-ig"),
        ("first_frame_ms", "Indulástól első rajzolt frame-ig"),
    ]
    for k, lbl in labels:
        if k in tm:
            lines.append(f"| {lbl} | {tm[k]:.1f} ms |")
    lines.append("")
else:
    lines.append("!! Az alapértelmezett benchmark nem adott eredményt.")
    lines.append("")

# 3. Oldalváltás
lines.append("## 3. Oldalváltás (koppintás → oldal kirajzolva)")
lines.append("")
if def_res and def_res.get("pages"):
    pgs = def_res["pages"]
    shows = [p["show_ms"] for p in pgs]
    frames = [p["to_frame_ms"] for p in pgs]
    lines.append(f"- **Átlag:** `show()` = {statistics.mean(shows):.1f} ms, első frame-ig = {statistics.mean(frames):.1f} ms")
    lines.append(f"- **Maximum:** `show()` = {max(shows):.1f} ms, első frame-ig = {max(frames):.1f} ms")
    lines.append("")
    lines.append("| Oldal | `show()` szinkron (ms) | Első frame-ig (ms) |")
    lines.append("| --- | ---: | ---: |")
    for p in pgs:
        lines.append(f"| `{p['page']}` | {p['show_ms']:.1f} | {p['to_frame_ms']:.1f} |")
    lines.append("")

# 3b. Oldalváltó animációk
if def_res and def_res.get("transitions"):
    tr = def_res["transitions"]
    lines.append("## 3b. Oldalváltó animációk (képkockák az átmenet alatt)")
    lines.append("")
    lines.append(f"- **Átlag FPS:** {statistics.mean(t['fps'] for t in tr):.1f} · "
                 f"**legrosszabb:** {min(t['fps'] for t in tr):.1f} · "
                 f"**leghosszabb képkocka:** {max(t['max_ms'] for t in tr):.1f} ms")
    lines.append("")
    lines.append("| Átmenet | Hossz (ms) | Első frame (ms) | Képkocka | FPS | p95 (ms) | Max (ms) |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for t in tr:
        lines.append(f"| {t['label']} | {t['duration_ms']} | {t['first_frame_ms']:.1f} | {t['frames']} | "
                     f"{t['fps']:.1f} | {t['p95_ms']:.1f} | {t['max_ms']:.1f} |")
    lines.append("")

# 4. Görgetés FPS
lines.append("## 4. Görgetés (FPS és CPU-terhelés)")
lines.append("")
if def_res and def_res.get("scroll"):
    lines.append("| Oldal | FPS | Frame p50 (ms) | Frame p95 (ms) | CPU (%) | Képkocka | Tartomány (px) |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for s in def_res["scroll"]:
        if "error" in s:
            lines.append(f"| `{s['page']}` | hiba: {s['error']} | - | - | - | - | - |")
        else:
            lines.append(
                f"| `{s['page']}` | {s['fps']:.1f} | {s['p50_ms']:.1f} | {s['p95_ms']:.1f} | "
                f"{s['cpu_pct']:.1f}% | {s['frames']} | {s['scroll_range_px']:.0f} |"
            )
    lines.append("")

# 5. Fő szál blokkolások (> 50 ms)
lines.append("## 5. Fő szál blokkolásai (> 50 ms)")
lines.append("")
if def_res is not None:
    blocks = def_res.get("blocks", [])
    gt50 = [b for b in blocks if b.get("gt50")]
    gt5 = [b for b in blocks if not b.get("gt50")]
    if gt50:
        lines.append("| Idő (ms) | Parancs | Hívási hely |")
        lines.append("| ---: | --- | --- |")
        for b in sorted(gt50, key=lambda x: -x["ms"]):
            lines.append(f"| {b['ms']:.1f} | `{b['cmd']}` | `{b.get('where', '')}` |")
        lines.append("")
    else:
        lines.append("Nincs 50 ms feletti `subprocess.run` blokkolás a fő szálon.")
        lines.append("")
    if gt5:
        lines.append(f"<details><summary>5–50 ms közötti főszál-hívások ({len(gt5)} db)</summary>")
        lines.append("")
        lines.append("| Idő (ms) | Parancs | Hívási hely |")
        lines.append("| ---: | --- | --- |")
        for b in sorted(gt5, key=lambda x: -x["ms"]):
            lines.append(f"| {b['ms']:.1f} | `{b['cmd']}` | `{b.get('where', '')}` |")
        lines.append("")
        lines.append("</details>")
        lines.append("")

# 6. GSK_RENDERER összehasonlítás
if do_rend == "1":
    lines.append("## 6. `GSK_RENDERER` összehasonlítás")
    lines.append("")
    lines.append("| Renderelő | Első frame (ms) | Oldalváltás átlag / max (ms) | Görgetés FPS (átlag) | Görgetés CPU (%) | Megjegyzés |")
    lines.append("| --- | ---: | ---: | ---: | ---: | --- |")
    for r in renderers_str.split():
        res, errs, raw = parse_perf_log(os.path.join(work, f"r_{r}.log"))
        if not res:
            note = errs[-1][:70] if errs else "sikertelen / nincs kimenet"
            lines.append(f"| `{r}` | - | - | - | - | {note} |")
            continue
        ff = res.get("timings", {}).get("first_frame_ms", 0.0)
        pgs = res.get("pages", [])
        avg_f = statistics.mean(p["to_frame_ms"] for p in pgs) if pgs else 0.0
        max_f = max((p["to_frame_ms"] for p in pgs), default=0.0)
        scs = [s for s in res.get("scroll", []) if "fps" in s]
        avg_fps = statistics.mean(s["fps"] for s in scs) if scs else 0.0
        avg_cpu = statistics.mean(s["cpu_pct"] for s in scs) if scs else 0.0
        note = "OK" if not errs else f"{len(errs)} figyelmeztetés"
        lines.append(
            f"| `{r}` | {ff:.1f} | {avg_f:.1f} / {max_f:.1f} | {avg_fps:.1f} | {avg_cpu:.1f}% | {note} |"
        )
    lines.append("")

md = "\n".join(lines) + "\n"
if out_path:
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(md)
else:
    print(md)
PY
