"""Pi5 Touch Home – teljesítménymérés (PTH_PERF=1, PTH_PERF_BENCH=1).

Alapértelmezésben (PTH_PERF nélkül) minden segédfüggvény azonnal visszatér,
így nincs mérési terhelés az éles működésben.
"""
import json
import os
import resource
import subprocess
import sys
import threading
import time

ENABLED = os.environ.get("PTH_PERF") == "1"
BENCH = os.environ.get("PTH_PERF_BENCH") == "1"

_EVENTS = []
_BLOCKS = []
_LOCK = threading.Lock()
_ORIG_SUBPROCESS_RUN = subprocess.run
_INSTALLED = False


def mark(tag, ms, detail=""):
    if not (ENABLED or BENCH):
        return
    ev = {"tag": tag, "ms": round(ms, 2)}
    if detail:
        ev["detail"] = detail
    with _LOCK:
        _EVENTS.append(ev)
    if ENABLED and not BENCH:
        msg = f"[PERF] {tag}: {ms:.1f} ms"
        if detail:
            msg += f" ({detail})"
        print(msg, file=sys.stderr, flush=True)


def record_block(cmd, ms, where=""):
    if not (ENABLED or BENCH):
        return
    if isinstance(cmd, (list, tuple)):
        cmd_str = " ".join(str(x) for x in cmd)
    else:
        cmd_str = str(cmd)
    if len(cmd_str) > 120:
        cmd_str = cmd_str[:117] + "..."
    item = {
        "cmd": cmd_str,
        "ms": round(ms, 2),
        "gt50": ms >= 50.0,
        "where": where,
    }
    with _LOCK:
        _BLOCKS.append(item)
    if ENABLED and ms >= 50.0 and not BENCH:
        print(f"[BLOCK >50ms] {ms:.1f} ms | {cmd_str} | {where}",
              file=sys.stderr, flush=True)


def install_subprocess_hook():
    global _INSTALLED
    if _INSTALLED or not (ENABLED or BENCH):
        return
    _INSTALLED = True

    def wrapped_run(*args, **kwargs):
        if threading.current_thread() is not threading.main_thread():
            return _ORIG_SUBPROCESS_RUN(*args, **kwargs)
        t0 = time.perf_counter()
        try:
            return _ORIG_SUBPROCESS_RUN(*args, **kwargs)
        finally:
            dt = (time.perf_counter() - t0) * 1000.0
            if dt >= 2.0:
                cmd = args[0] if args else kwargs.get("args", "")
                where = ""
                try:
                    import traceback
                    frames = traceback.extract_stack(limit=8)
                    relevant = [f"{os.path.basename(f.filename)}:{f.lineno}:{f.name}"
                                for f in frames[:-1]
                                if "launcher.py" in f.filename or "_ui.py" in f.filename
                                or "updates.py" in f.filename or "tiles.py" in f.filename]
                    where = " -> ".join(relevant[-3:])
                except Exception:
                    pass
                record_block(cmd, dt, where)

    subprocess.run = wrapped_run


def _find_scrolled_window(widget):
    from gi.repository import Gtk
    if isinstance(widget, Gtk.ScrolledWindow):
        return widget
    child = widget.get_first_child()
    while child is not None:
        res = _find_scrolled_window(child)
        if res is not None:
            return res
        child = child.get_next_sibling()
    return None


def _percentile(vals, pct):
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round((pct / 100.0) * (len(s) - 1)))))
    return s[idx]


def run_benchmark(app, timings):
    """Végigméri az összes oldalt és görgetést, majd PERF_RESULT JSON-t ír és kilép."""
    from gi.repository import GLib

    pages = [
        "settings", "ds:megjelenes", "ds:kijelzo", "ds:kijelzo/felbontas", "ds:hang",
        "ds:halozat", "ds:halozat/wifi", "ds:halozat/bluetooth", "ds:kezdolap",
        "ds:android", "ds:android/alkalmazasok", "ds:android/gyari",
        "ds:szolgaltatasok", "ds:szolgaltatasok/bemondasok", "ds:szolgaltatasok/smb",
        "ds:szolgaltatasok/vnc", "ds:szolgaltatasok/ssh",
        "ds:hely_ido", "ds:hely_ido/hely", "ds:hely_ido/idozona",
        "ds:rendszer", "ds:rendszer/frissites", "ds:rendszer/orajel", "ds:rendszer/nevjegy",
        "ds:fejlesztoi", "apps",
    ]
    scroll_pages = ["ds:szolgaltatasok/bemondasok", "ds:szolgaltatasok/ssh", "ds:kijelzo",
                    "ds:hang", "ds:android/gyari", "ds:rendszer/orajel", "ds:fejlesztoi", "apps"]

    # a Fejlesztői kategória a mérés idejére látszik (csak memóriában, nem mentjük)
    frame = getattr(app, "settings_frame", None)
    app._perf_saved_dev = bool(frame.m.SETTINGS.get("developer_mode")) if frame else False
    if frame is not None:
        frame.m.SETTINGS["developer_mode"] = True
        frame.refresh_rail()

    results = {
        "renderer": os.environ.get("GSK_RENDERER", "(alap)"),
        "timings": dict(timings),
        "pages": [],
        "scroll": [],
        "transitions": [],
        "blocks": [],
        "events": [],
    }

    idx = {"i": 0}
    sidx = {"i": 0}

    def measure_next_page():
        if idx["i"] >= len(pages):
            GLib.timeout_add(200, start_scroll_tests)
            return False
        name = pages[idx["i"]]
        idx["i"] += 1

        t_show_0 = time.perf_counter()
        _show(name)
        show_ms = (time.perf_counter() - t_show_0) * 1000.0

        drawn = {"done": False}

        def on_tick(_w, _clock):
            if drawn["done"]:
                return False
            drawn["done"] = True
            frame_ms = (time.perf_counter() - t_show_0) * 1000.0
            results["pages"].append({
                "page": name,
                "show_ms": round(show_ms, 2),
                "to_frame_ms": round(frame_ms, 2),
            })
            GLib.timeout_add(220, measure_next_page)
            return False

        app.win.add_tick_callback(on_tick)
        return False

    def start_scroll_tests():
        if sidx["i"] >= len(scroll_pages):
            GLib.timeout_add(300, start_transitions)
            return False
        name = scroll_pages[sidx["i"]]
        sidx["i"] += 1
        _show(name, animate=False)

        if name == "apps" and getattr(app, "apps_page", None) is not None:
            t_s0 = time.perf_counter()
            for q in ("i", "id", "ido", "idojaras", "nincsilyenapp", ""):
                app.apps_page.search_entry.set_text(q)
            mark("apps_search_typing", (time.perf_counter() - t_s0) * 1000.0, "6 lépés")

        def begin_scroll():
            cur = app.stack.get_visible_child()
            if name.startswith("ds:"):
                sw = app.settings_frame.current_scroller()
            else:
                sw = _find_scrolled_window(cur) if cur is not None else None
            if sw is None:
                results["scroll"].append({"page": name, "error": "nincs ScrolledWindow"})
                GLib.timeout_add(100, start_scroll_tests)
                return False

            adj = sw.get_vadjustment()
            upper = max(100.0, float(adj.get_upper()) - float(adj.get_page_size()))
            # Ha a tartalom nem elég magas a görgetéshez, legalább kis tartományt mozgatunk
            span = max(1.0, upper)
            st = {
                "t0": None,
                "last": None,
                "frames": 0,
                "dts": [],
                "cpu0": None,
            }
            dur = 2.2

            def tick(_w, _clock):
                now = time.perf_counter()
                if st["t0"] is None:
                    st["t0"] = now
                    st["last"] = now
                    ru = resource.getrusage(resource.RUSAGE_SELF)
                    st["cpu0"] = ru.ru_utime + ru.ru_stime
                    adj.set_value(0.0)
                    return True
                elapsed = now - st["t0"]
                dt_ms = (now - st["last"]) * 1000.0
                st["last"] = now
                st["frames"] += 1
                st["dts"].append(dt_ms)

                if elapsed >= dur:
                    ru = resource.getrusage(resource.RUSAGE_SELF)
                    cpu1 = ru.ru_utime + ru.ru_stime
                    cpu_pct = ((cpu1 - st["cpu0"]) / max(elapsed, 0.001)) * 100.0
                    fps = st["frames"] / max(elapsed, 0.001)
                    adj.set_value(0.0)
                    results["scroll"].append({
                        "page": name,
                        "frames": st["frames"],
                        "elapsed_s": round(elapsed, 3),
                        "fps": round(fps, 1),
                        "p50_ms": round(_percentile(st["dts"], 50), 2),
                        "p95_ms": round(_percentile(st["dts"], 95), 2),
                        "cpu_pct": round(cpu_pct, 1),
                        "scroll_range_px": round(span, 1),
                    })
                    GLib.timeout_add(120, start_scroll_tests)
                    return False

                # Háromszög-hullámú görgetés le és fel
                frac = elapsed / dur
                pos = (frac * 2.0) if frac < 0.5 else (2.0 - frac * 2.0)
                adj.set_value(pos * span)
                return True

            app.win.add_tick_callback(tick)
            return False

        GLib.timeout_add(300, begin_scroll)
        return False

    # --- oldalváltó animációk: képkockák a teljes átmenet alatt (v0.3 dizájnrendszer) ---
    trans = []
    if frame is not None:
        for _rep in range(3):
            trans += [
                ("Beállítások → kezdőlap (fő oldalváltás, áttűnés)", lambda: app.show("home"), 170),
                ("Kezdőlap → Összes app (fő oldalváltás, áttűnés)", lambda: app.show("apps"), 170),
                ("Összes app → Kezdőlap (fő oldalváltás, áttűnés)", lambda: app.show("home"), 170),
                ("Kezdőlap → Beállítások (fő oldalváltás, áttűnés)", lambda: app.show("settings"), 170),
                ("Kategóriaváltás (áttűnés)", lambda: frame.select("megjelenes"), 150),
                ("Kategóriaváltás vissza (áttűnés)", lambda: frame.select("kijelzo"), 150),
                ("Aloldal be (rácsúszás)", lambda: frame.push("felbontas"), 180),
                ("Aloldal vissza (lecsúszás)", lambda: frame.back(), 180),
                ("Kategóriaváltás: Android (áttűnés)", lambda: frame.select("android"), 150),
                ("Aloldal be: Gyári alkalmazások (hosszú lista)", lambda: frame.push("gyari"), 180),
                ("Aloldal vissza (lecsúszás)", lambda: frame.back(), 180),
                ("Kategóriaváltás vissza (áttűnés)", lambda: frame.select("kijelzo"), 150),
            ]
    tidx = {"i": 0}

    def start_transitions():
        if tidx["i"] >= len(trans):
            GLib.idle_add(finish)
            return False
        label, action, dur_ms = trans[tidx["i"]]
        tidx["i"] += 1
        st = {"t0": time.perf_counter(), "ticks": []}

        def tick(_w, _clock):
            now = time.perf_counter()
            st["ticks"].append(now)
            if (now - st["t0"]) * 1000.0 < dur_ms + 60:
                return True
            tk = st["ticks"]
            dts = [(b - a) * 1000.0 for a, b in zip(tk, tk[1:], strict=False)]
            span = tk[-1] - tk[0]
            results["transitions"].append({
                "label": label,
                "duration_ms": dur_ms,
                "first_frame_ms": round((tk[0] - st["t0"]) * 1000.0, 2),
                "frames": len(tk),
                "fps": round((len(tk) - 1) / span, 1) if span > 0 else 0.0,
                "p95_ms": round(_percentile(dts, 95), 2),
                "max_ms": round(max(dts), 2) if dts else 0.0,
            })
            GLib.timeout_add(350, start_transitions)
            return False

        app.win.add_tick_callback(tick)
        action()
        return False

    def finish():
        if frame is not None:
            frame.m.SETTINGS["developer_mode"] = app._perf_saved_dev
        with _LOCK:
            results["blocks"] = list(_BLOCKS)
            results["events"] = list(_EVENTS)
        print("PERF_RESULT: " + json.dumps(results, ensure_ascii=False), flush=True)
        app.quit()
        return False

    def _show(name, animate=True):
        if name.startswith("ds:"):
            app.show("settings")
            app.settings_frame.open(name[3:], animate=animate)
        else:
            app.show(name)

    GLib.timeout_add(500, measure_next_page)
