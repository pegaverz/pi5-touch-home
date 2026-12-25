#!/usr/bin/env python3
"""Pi5 Touch Home – Képkeret: tétlen kijelzőn a gazda fotói, órával és időjárással.

- A tétlenséget a kompozitor jelzi (idle_watch.py), nincs folyamatos lekérdezés.
- A képeket külön, rövid életű folyamat (`photo_frame.py --prepare …`) kicsinyíti
  képernyőméretre: egy sérült fájl nem döntheti le a Kezdőlapot, és a dekódoló memóriája
  minden kép után felszabadul. Egyszerre legfeljebb két kép van a memóriában.
- A keret `gtk4-layer-shell` OVERLAY réteg: minden app, a fejléc és az alsó sáv fölött van,
  az alatta lévő ablakhoz nem nyúl. Az első érintés csak kilép.

A GTK nélküli rész (indulási feltételek, képválasztás, képelőkészítés) unittesztelhető.
"""
import math
import os
import random
import subprocess
import sys
import threading
import time
import unicodedata

import settings as pth_settings
import wallpaper as pth_wallpaper

APP_IDLE_S = 15 * 60          # megnyitott appnál (receptolvasás)
RETRY_S = 30                  # ha tétlen a gép, de valami épp akadályozza az indulást
PLAYING_RETRY_S = 60
QUIET_AFTER_PLAYING_S = 180   # két videó közti szünetben ne induljon el
ANDROID_CHECK_S = 60          # kitett keret alatt: elindult-e lejátszás az Androidban
AWAKE_MS = 2000
WAKE_MS = 400
TRANSITION_S = 1.2
FADE_IN_S = 0.7
FADE_OUT_S = 0.2
ZOOM_MAX = 1.06
ZOOM_FPS_720P = 6             # processzoros rajzolásnál
ZOOM_FPS_GPU = 26             # videokártyával: a képernyőméret nem számít
PREPARE_TIMEOUT_S = 25
UPDATE_LOCK = "/run/pi5-touch-home-update.lock"

FRAME_FOLDER = "Képkeret"      # a Könyvtár/Képek mappában; máshonnan soha nem mutat képet
PHOTO_EXTS = (".jpg", ".jpeg", ".png", ".webp")
HEIF_EXTS = (".heic", ".heif")
HEIF_LOADER_DIRS = ("/usr/lib",)
# Ezek között fekvő képnek számít és kitölti a képernyőt (4:3 … 21:9); a többi elmosott hátteret kap
FILL_RATIO = (1.3, 2.4)

HARD_BLOCKS = ("first_run", "updating", "android_setup", "trial", "clean_lock",
               "power_menu", "question", "home_panel", "alarm", "launching", "arranging")


# ---------------------------------------------------------------- indulási feltételek
def start_block(st, manual=False):
    """Miért nem indulhat most a képkeret; üres szöveg, ha indulhat.

    st: a HARD_BLOCKS kulcsai, továbbá enabled, place ("home" | "app") és playing
    (True | False | None = nem tudni). A „Kipróbálás” és a csempe (manual) a kikapcsolt
    beállítást és a lejátszást nem nézi.
    """
    for key in HARD_BLOCKS:
        if st.get(key):
            return key
    if manual:
        return ""
    if not st.get("enabled", True):
        return "disabled"
    if st.get("place") != "home" and st.get("playing") is not False:
        return "playing" if st.get("playing") else "unknown"
    return ""


def closing_reason(st):
    """Kitett keret alatt: olyan állapot, amitől magától el kell tűnnie."""
    return next((k for k in HARD_BLOCKS if k not in ("launching", "updating") and st.get(k)), "")


def visible_apps(windows, ignored):
    """A látszó (le nem rakott) app-ablakok azonosítói; üres = a Kezdőlap ablaka van elöl."""
    return [str(w.get("app_id") or "").lower() for w in windows or ()
            if not w.get("minimized") and not ignored(w.get("app_id"), w.get("title"))]


def player_is_front(media, app_ids):
    """Igaz, ha a lejátszó (MPRIS) ahhoz az apphoz tartozik, amelyik látszik."""
    if not media or not media.get("playing"):
        return False
    name = str(media.get("bus_name") or "").rsplit("MediaPlayer2.", 1)[-1].split(".", 1)[0].lower()
    if not name:
        return True
    if name.startswith("chrom"):
        return any(a.startswith(("chrom", "google-chrome")) for a in app_ids)
    return any(name in a or (a and a in name) for a in app_ids)


def update_running(lock_path=UPDATE_LOCK, locks_path="/proc/locks"):
    """Fut-e frissítő (bárhonnan indítva); a zárat nem érinti, csak a rendszer zárlistáját nézi."""
    try:
        ino = os.stat(lock_path).st_ino
        with open(locks_path, encoding="ascii", errors="replace") as f:
            return any(ln.split()[5].rsplit(":", 1)[-1] == str(ino)
                       for ln in f if len(ln.split()) > 5)
    except OSError:
        return False


# ---------------------------------------------------------------- képválasztás
def heif_supported(dirs=HEIF_LOADER_DIRS):
    """Fent van-e a Debian `heif-gdk-pixbuf` csomagja (iPhone-képek)."""
    import glob
    return any(glob.glob(os.path.join(d, "*", "gdk-pixbuf-2.0", "*", "loaders", "*heif*.so"))
               for d in dirs)


class PhotoLibrary:
    """Véletlen sorrend ismétlés nélkül; az új és törölt képeket a mappák dátumából veszi észre."""

    def __init__(self, root=None, rng=None, heif=None):
        self.root = root
        self.rng = rng or random.Random()  # noqa: S311  # képsorrend, nem biztonsági cél
        self.exts = PHOTO_EXTS + (HEIF_EXTS if (heif_supported() if heif is None else heif) else ())
        self._dirs = None         # mappa → mtime
        self._all = set()
        self._left = []
        self._bad = {}            # útvonal → (mtime, méret): míg nem változik, kimarad
        self._last = None

    def _bases(self):
        """(Képek, [Képkeret]): a gazda kisbetűvel vagy macOS-ről (bontott ékezettel) létrehozott
        mappája is számít, a telepítőé mellett."""
        root = pth_wallpaper.pictures_dir(self.root)
        try:
            with os.scandir(root) as entries:
                return root, [e.path for e in entries
                              if unicodedata.normalize("NFC", e.name).casefold() == FRAME_FOLDER.casefold()
                              and e.is_dir(follow_symlinks=False)]
        except OSError:
            return root, []

    @staticmethod
    def _mtime(path):
        try:
            return os.stat(path).st_mtime_ns
        except OSError:
            return None

    def _stamp(self, path):
        """A mappa dátuma; épp most módosult mappánál olyan érték, ami újabb átnézést kér."""
        m = self._mtime(path)
        return m if m is None or time.time_ns() - m > 3_000_000_000 else -1

    def _changed(self):
        return self._dirs is None or any(self._mtime(d) != m for d, m in self._dirs.items())

    def refresh(self):
        if not self._changed():
            return
        root, bases = self._bases()
        dirs, found = {root: self._stamp(root)}, set()
        for base in bases:
            for cur, subs, files in os.walk(base):
                dirs[cur] = self._stamp(cur)
                subs[:] = [d for d in subs if not d.startswith(".")]
                for name in files:
                    if name.lower().endswith(self.exts) and not name.startswith("."):
                        found.add(os.path.join(cur, name))
        self._dirs = dirs
        new = sorted(found - self._all)
        self._left = [p for p in self._left if p in found]
        for path in new:
            self._left.insert(self.rng.randint(0, len(self._left)), path)
        self._all = found
        self._bad = {p: s for p, s in self._bad.items() if p in found}

    def count(self):
        self.refresh()
        return len(self._all)

    @staticmethod
    def _sig(path):
        try:
            st = os.stat(path)
            return st.st_mtime_ns, st.st_size
        except OSError:
            return None

    def _usable(self, path):
        sig = self._sig(path)
        return sig is not None and self._bad.get(path) != sig

    def next(self):
        """A következő kép útvonala; None, ha nincs egyetlen használható fotó sem."""
        self.refresh()
        for _round in range(2):
            while self._left:
                path = self._left.pop()
                if self._usable(path):
                    self._last = path
                    return path
            pool = sorted(p for p in self._all if self._usable(p))
            self.rng.shuffle(pool)
            if len(pool) > 1 and pool[-1] == self._last:
                pool[0], pool[-1] = pool[-1], pool[0]
            self._left = pool
        return None

    def mark_bad(self, path):
        self._bad[path] = self._sig(path)


class BuiltinCycle:
    """Fotó nélkül a beépített háttérképek, szintén ismétlés nélkül."""

    def __init__(self, rng=None):
        self.rng = rng or random.Random()  # noqa: S311  # képsorrend, nem biztonsági cél
        self._left = []
        self._last = None

    def next(self):
        if not self._left:
            self._left = [b["key"] for b in pth_wallpaper.BUILTINS]
            self.rng.shuffle(self._left)
            if self._left[-1] == self._last:
                self._left.reverse()
        self._last = self._left.pop()
        return self._last


def animation_sequence(setting, animations_on=True):
    """Képenként a következő animáció neve (végtelen)."""
    if not animations_on:
        order = ("cut",)
    elif setting in ("fade", "zoom", "slide"):
        order = (setting,)
    else:
        order = ("fade", "zoom", "slide")
    while True:
        yield from order


def zoom_range(seconds):
    """A lassú nagyítás mértéke: 30 mp-től 6%, rövidebb képváltásnál arányosan kisebb, így a
    mozgás sebessége nem nő, és kevés képkockával is sima marad."""
    return (ZOOM_MAX - 1.0) * min(1.0, max(1.0, seconds) / 30.0)


def zoom_fps(w, h, seconds, gpu=False):
    """Képkocka/mp, hogy a rajzolás a Pi egy magjának 15%-a alatt maradjon. Processzorral egy
    lépés a kép szélén kb. 0,1 képpont, és a költség a területtel nő; videokártyával 0,05."""
    speed = w / 2 * zoom_range(seconds) / max(1.0, seconds)
    if gpu:
        return max(1, min(ZOOM_FPS_GPU, round(speed / 0.05)))
    cap = max(3, round(ZOOM_FPS_720P * 1280 * 720 / max(1, w * h)))
    return max(1, min(cap, round(speed / 0.1)))


def shade_pixels(w, h, right=False):
    """A szöveg alatti finom sötétítés (előszorzott RGBA), a bal vagy jobb alsó sarokból.

    Kész textúraként a videokártya nyújtja ki; CSS-színátmenetként a GTK minden képkockánál
    processzorral rajzolná újra a teljes képernyőt.
    """
    out = bytearray()
    for y in range(h):
        fy = (h - y - 0.5) / h
        row = []
        for x in range(w):
            d = math.sqrt((((x + 0.5) / w) ** 2 + fy * fy) / 2.0)
            a = 0.66 - 0.14 * d / 0.3 if d < 0.3 else 0.52 * max(0.0, 1.0 - (d - 0.3) / 0.36)
            row.append(bytes((round(6 * a), round(10 * a), round(16 * a), round(255 * a))))
        out += b"".join(reversed(row) if right else row)
    return bytes(out)


# ---------------------------------------------------------------- képelőkészítés (külön folyamat)
def _open_heif(path, image_mod):
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf
    pb = GdkPixbuf.Pixbuf.new_from_file(path)
    mode = "RGBA" if pb.get_has_alpha() else "RGB"
    return image_mod.frombytes(mode, (pb.get_width(), pb.get_height()), pb.get_pixels(),
                               "raw", mode, pb.get_rowstride())


def compose(im, w, h):
    """A képernyőre illesztett RGB kép: fekvőnél kitöltés, különben teljes kép elmosott háttéren."""
    from PIL import Image, ImageEnhance, ImageFilter, ImageOps
    if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
        im = im.convert("RGBA")
        base = Image.new("RGB", im.size, (18, 24, 32))
        base.paste(im, mask=im.getchannel("A"))
        im = base
    else:
        im = im.convert("RGB")
    lo, hi = FILL_RATIO
    if lo <= im.width / im.height <= hi:
        return ImageOps.fit(im, (w, h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.45))
    front = ImageOps.contain(im, (w, h), method=Image.Resampling.LANCZOS)
    back = ImageOps.fit(front, (max(16, w // 8), max(9, h // 8)), method=Image.Resampling.BILINEAR)
    back = back.filter(ImageFilter.GaussianBlur(6)).resize((w, h), Image.Resampling.BICUBIC)
    back = ImageEnhance.Brightness(back).enhance(0.6)
    back.paste(front, ((w - front.width) // 2, (h - front.height) // 2))
    return back


def prepare(key, w, h):
    """Egy fotó vagy beépített háttér képernyőméretű RGB képe. Hibás fájlnál kivétel."""
    from PIL import Image, ImageOps
    if key in pth_wallpaper.BUILTIN_MAP:
        pth_wallpaper._ensure_pil()
        return pth_wallpaper._render_builtin_pil(pth_wallpaper.BUILTIN_MAP[key], w, h)
    if key.lower().endswith(HEIF_EXTS):
        return compose(_open_heif(key, Image), w, h)
    with Image.open(key) as im:
        im.draft("RGB", (max(w, h), max(w, h)))    # JPEG: eleve kicsinyítve dekódol
        return compose(ImageOps.exif_transpose(im), w, h)


def prepare_main(argv):
    """`photo_frame.py --prepare KULCS SZxM`: nyers RGB képpontok a kimenetre."""
    try:
        w, h = (int(v) for v in argv[1].split("x"))
        im = prepare(argv[0], w, h)
        sys.stdout.buffer.write(im.tobytes())
        sys.stdout.buffer.flush()
        return 0
    except Exception as e:  # noqa: BLE001  # bármilyen hibás fájl: csendben kimarad
        sys.stderr.write(f"{type(e).__name__}\n")
        return 3


def run_prepare(key, w, h, timeout=PREPARE_TIMEOUT_S):
    """A segédfolyamat eredménye (bytes), vagy None, ha a kép nem használható."""
    cmd = [sys.executable, os.path.abspath(__file__), "--prepare", key, f"{w}x{h}"]
    if os.name == "posix":
        cmd = ["nice", "-n", "10", *cmd]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)  # noqa: S603  # fix parancslista
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 and len(r.stdout) == w * h * 3 else None


class PhotoSource:
    """A következő mutatható kép: fotó, vagy ha nincs használható, beépített háttér."""

    def __init__(self, library=None, builtins=None, prepare_fn=run_prepare):
        self.library = library or PhotoLibrary()
        self.builtins = builtins or BuiltinCycle()
        self._prepare = prepare_fn
        self._lock = threading.Lock()

    def load(self, w, h, cancelled=lambda: False):
        with self._lock:
            while not cancelled():
                key = self.library.next()
                if key is None:
                    return self._prepare(self.builtins.next(), w, h)
                data = self._prepare(key, w, h)
                if data is not None:
                    return data
                self.library.mark_bad(key)
        return None


def frame_config(cfg):
    """A képkeret beállításai (a settings.py már ellenőrizte őket)."""
    out = dict(pth_settings.PHOTO_FRAME_DEFAULTS)
    out.update((cfg or {}).get("photo_frame") or {})
    return out


def idle_seconds(cfg):
    """(Kezdőlap, app) indulási idő mp-ben; próbához a PTH_FRAME_HOME_S / PTH_FRAME_APP_S rövidíti."""
    def env(name, default):
        v = os.environ.get(name, "")
        return int(v) if v.isdigit() and int(v) > 0 else default
    return (env("PTH_FRAME_HOME_S", int(frame_config(cfg)["home_minutes"]) * 60),
            env("PTH_FRAME_APP_S", APP_IDLE_S))


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--prepare":
        sys.exit(prepare_main(sys.argv[2:]))
    print(__doc__, file=sys.stderr)
    sys.exit(64)
