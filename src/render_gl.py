#!/usr/bin/env python3
"""Pi5 Touch Home – a Kezdőlap rajzolójának kiválasztása (videokártya vagy processzor).

A GTK 4.18 az EGL-től konfigurációt kér, de nem mondja meg, milyen OpenGL-hez
(`EGL_RENDERABLE_TYPE`); ilyenkor az EGL-szabvány az OpenGL ES 1-et érti alatta. A Raspberry Pi
OS Mesája (26-tól) az ES 1-et már nem tudja, ezért a GTK „No EGL configuration available”
hibával processzoros rajzolásra vált. A `setup()` a Kezdőlap folyamatában kiegészíti ezt az egy
kérést (OpenGL ES 3), a rendszer többi programjához és a csomagokhoz nem nyúl.

Visszaút: ha a videokártyás Kezdőlap összeomlik, a `launcher-watchdog.sh` a `crashed` paranccsal
jelzi, és a következő indulás már processzorral rajzol: a gép újraindításáig, ismételt hibánál a
következő frissítésig (Pi5 Touch Home, GTK vagy Mesa).

GTK nélkül importálható; a `setup()`-ot a `gi.repository.Gtk` betöltése ELŐTT kell hívni.
"""
import ctypes
import glob
import json
import os
import sys

EGL_NONE = 0x3038
EGL_RENDERABLE_TYPE = 0x3040
EGL_OPENGL_ES3_BIT = 0x0040
MAX_CRASHES = 2            # ennyi összeomlás után a következő frissítésig marad a processzor

_LIB_GLOBS = ("/usr/lib/*/libgtk-4.so.1.*", "/usr/lib/*/libgallium-*.so")
_CHOOSE = ctypes.CFUNCTYPE(ctypes.c_uint, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int),
                           ctypes.POINTER(ctypes.c_void_p), ctypes.c_int,
                           ctypes.POINTER(ctypes.c_int))
_keep = []                 # a C-ből hívott függvénynek a folyamat végéig élnie kell
_state = {"mode": "", "reason": "", "name": ""}


# ---------------------------------------------------------------- visszaesés összeomlás után
def _cache_dir():
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "pi5-touch-home")


def _runtime_dir():
    base = os.environ.get("XDG_RUNTIME_DIR") or os.path.join(_cache_dir(), "run")
    return os.path.join(base, "pi5-touch-home")


def _crash_paths():
    # tele lemeznél a futásidejű (memóriában lévő) mappa a tartalék
    return (os.path.join(_cache_dir(), "launcher-gpu-crash.json"),
            os.path.join(_runtime_dir(), "launcher-gpu-crash.json"))


def _active_path():
    return os.path.join(_runtime_dir(), "launcher-renderer")


def _write(path, text):
    tmp = f"{path}.tmp.{os.getpid()}"
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


def _boot_id():
    try:
        with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as f:
            return f.read().strip()
    except OSError:
        return ""


def _versions():
    """A rajzolást befolyásoló részek azonosítója; változásakor a videokártya új esélyt kap."""
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION")
    try:
        with open(here, encoding="utf-8") as f:
            out = [f.read().strip()]
    except OSError:
        out = [""]
    for pat in _LIB_GLOBS:
        out += sorted(os.path.basename(p) for p in glob.glob(pat))
    return "|".join(out)


def _read_crash():
    ver = _versions()
    best = {}
    for path in _crash_paths():
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            if (isinstance(d, dict) and d.get("versions") == ver
                    and int(d.get("count", 0)) > int(best.get("count", 0))):
                best = d
        except (OSError, ValueError, TypeError):
            continue
    return best


def gpu_blocked():
    """Miért nem használható most a videokártya; üres szöveg, ha használható."""
    d = _read_crash()
    if not d:
        return ""
    if int(d["count"]) >= MAX_CRASHES:
        return "ismételt összeomlás, a következő frissítésig"
    return "összeomlás, a gép újraindításáig" if d.get("boot") == _boot_id() else ""


def note_crash(rc=0):
    """A Kezdőlap összeomlott. Igaz, ha videokártyával rajzolt, és ezért a következő indulás
    processzoros lesz."""
    try:
        with open(_active_path(), encoding="utf-8") as f:
            if f.read().strip() != "gpu":
                return False
    except OSError:
        return False
    rec = json.dumps({"count": int(_read_crash().get("count", 0)) + 1, "boot": _boot_id(),
                      "versions": _versions(), "rc": rc})
    return any([_write(p, rec) for p in _crash_paths()])


# ---------------------------------------------------------------- az EGL-kérés kiegészítése
def complete_request(attribs):
    """Az EGL-kérés (nullával zárás nélküli kulcs–érték lista) a hiányzó OpenGL-típussal."""
    if EGL_RENDERABLE_TYPE in attribs[::2]:
        return None
    return [*attribs, EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT]


def make_choose_config(original):
    """Az `eglChooseConfig` helyettese: előbb változatlanul kérdez, és csak nulla találatnál, a
    kiegészített kéréssel próbálja újra. Így ép GTK / Mesa mellett semmit sem változtat."""
    def choose(dpy, attribs, configs, size, count):
        ok = original(dpy, attribs, configs, size, count)
        if not ok or not count or count[0] > 0 or not attribs:
            return ok
        req, i = [], 0
        while attribs[i] != EGL_NONE:
            req += [attribs[i], attribs[i + 1]]
            i += 2
        full = complete_request(req)
        if full is None:
            return ok
        return original(dpy, (ctypes.c_int * (len(full) + 1))(*full, EGL_NONE), configs, size, count)
    return choose


def _patch_egl():
    """A GTK a libepoxy mutatóján át hívja az EGL-t; ezt az egy mutatót cseréljük ki."""
    slot = ctypes.c_void_p.in_dll(ctypes.CDLL("libepoxy.so.0"), "epoxy_eglChooseConfig")
    original = _CHOOSE(("eglChooseConfig", ctypes.CDLL("libEGL.so.1")))
    hook = _CHOOSE(make_choose_config(original))
    _keep.append(hook)
    slot.value = ctypes.cast(hook, ctypes.c_void_p).value


# ---------------------------------------------------------------- memória
M_MMAP_THRESHOLD = -3          # glibc mallopt
BIG_BLOCK = 256 * 1024


def return_big_blocks():
    """A nagy (kép-) pufferek saját lapokra kerülnek, és felszabadításkor rögtön visszajutnak a
    rendszerhez; a glibc alapból menet közben emeli a határt, és a kupac széttöredezik. Csak erre a
    folyamatra érvényes: környezeti változóként a megnyitott appok is örökölnék."""
    try:
        return bool(ctypes.CDLL(None).mallopt(M_MMAP_THRESHOLD, BIG_BLOCK))
    except (AttributeError, OSError, TypeError):
        return False


# ---------------------------------------------------------------- indulás
def setup(environ=None, cpu_only=False, patch=_patch_egl):
    """Beállítja a rajzolót; visszaadja: "gpu" vagy "cpu". Kivételt nem dob."""
    env = os.environ if environ is None else environ
    if cpu_only:
        reason = "biztonságos mód"
    elif env.get("PTH_RENDER_CPU") == "1":
        reason = "utolsó próba a biztonságos mód előtt"
    elif env.get("GSK_RENDERER") == "cairo":
        reason = "GSK_RENDERER=cairo"
    else:
        try:
            reason = gpu_blocked()
        except Exception as e:  # noqa: BLE001  # hibás állapotfájl nem akadályozhatja az indulást
            reason = f"állapothiba: {type(e).__name__}"
    if not reason:
        try:
            patch()
        except Exception as e:  # noqa: BLE001  # hiányzó könyvtár: marad a mindig működő rajzoló
            reason = f"EGL: {type(e).__name__}: {e}"
    if reason:
        env["GSK_RENDERER"] = "cairo"
        env["GDK_DISABLE"] = "vulkan,gl"
    else:
        env.setdefault("GSK_RENDERER", "ngl")
        env.setdefault("GDK_DISABLE", "vulkan")
    mode = "cpu" if reason else "gpu"
    _state.update(mode=mode, reason=reason, name="")
    if not env.get("PTH_TEST"):      # a tesztpéldány ne írja át a futó Kezdőlap jelzését
        _write(_active_path(), mode + "\n")
    return mode


def is_gpu():
    """Igaz, ha a Kezdőlap ablakát ténylegesen a videokártya rajzolja (a `report()` után tudható)."""
    return bool(_state["name"]) and _state["name"] != "CairoRenderer"


def report(window, log=None):
    """A ténylegesen használt rajzoló naplózása, miután az ablak megjelent."""
    try:
        native = window.get_native()
        renderer = native.get_renderer() if native is not None else None
        if renderer is None:
            return ""
        name = type(renderer).__name__.removeprefix("Gsk")
    except Exception:  # noqa: BLE001  # csak napló
        return ""
    reason = _state["reason"]
    _state["name"] = name
    if not is_gpu() and _state["mode"] == "gpu":
        reason = "a videokártyás rajzoló nem indult el"
        try:
            window.get_display().prepare_gl()
        except Exception as e:  # noqa: BLE001  # a GTK hibaszövege az ok
            reason += f": {e}"
        _state.update(mode="cpu", reason=reason)
        if not os.environ.get("PTH_TEST"):
            _write(_active_path(), "cpu\n")
    if log is not None:
        log("sys", "renderer", "launcher", name=name, gpu=is_gpu(), reason=reason)
    if reason:
        print(f"Rajzolás processzorral ({name}): {reason}", file=sys.stderr, flush=True)
    return name


def main(argv):
    if len(argv) >= 2 and argv[1] == "crashed":
        rc = int(argv[2]) if len(argv) > 2 and argv[2].isdigit() else 0
        return 0 if note_crash(rc) else 1
    print("Használat: render_gl.py crashed KILÉPÉSI_KÓD", file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv))
