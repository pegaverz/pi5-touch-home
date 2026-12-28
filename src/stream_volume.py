"""Pi5 Touch Home: a többi app hangereje bemondás alatt – lehalkítás és biztos visszaállítás (GTK nélkül).

A hangrendszer (WirePlumber) appnként megjegyzi az utolsó hangerőt, és az app következő
hangfolyamát azzal indítja. Ha egy hangfolyam lehalkítva szűnik meg, az új a lehalkított értéket
kapja. Ezért az eredeti hangerőt az apphoz jegyezzük meg, lemezen, és addig tartjuk számon, amíg
vissza nem állt.

Halkít a bemondás-szolgáltatás és a Beállítások próbahangja (Ducking), visszaállít ugyanez a két
folyamat és a Kezdőlap (restore). Két zárfájl tartja rendben őket; a rendszer mindkettőt elengedi, ha
a folyamat meghal:
  .lock  az állapotfájl és a hozzá tartozó hangerő-állítás idejére, kizárólagosan
  .hold  amíg valaki halkít, megosztottan: addig más nem állít vissza, az utolsó halkító teszi meg
A hívások pactl-t futtatnak, ezért a felület szálából nem hívhatók.
"""
import contextlib
import json
import logging
import os
import subprocess
import tempfile
import time

try:
    import fcntl
except ImportError:  # Windows unittest
    fcntl = None

STATE_PATH = os.environ.get("PTH_STREAM_VOLUME_STATE",
                            os.path.expanduser("~/.cache/pi5-touch-home/speaker-duck.json"))
SPEAKER_APP = "pi5-touch-home-speaker"   # a bemondás saját hangja: ahhoz nem nyúlunk
ANDROID_APP = "Waydroid"      # az Android hangja: a hangerejét a rendszer csúszkája adja, itt mindig 100%
FULL_VOL = 65536              # 100% a hangrendszer nyers skáláján
VOL_TOL = 330                 # ~0,5%: ennyi eltérés még ugyanaz a hangerő (kerekítés)
DONE_KEEP_S = 10              # visszaállítás után ennyi ideig még olvasható a régi, lehalkított érték
MAX_RECORDS = 32
LOCK_WAIT_S = 3
PACTL_TIMEOUT_S = 2           # a zár alatt futó pactl ne tartsa fel sokáig a többi folyamatot
# A hangfolyam állandó azonosítója: ugyanaz a sorrend, amivel a WirePlumber megjegyzi
KEY_PROPS = ("media.role", "application.id", "application.name", "media.name", "node.name")

log = logging.getLogger("stream_volume")


# ---------------- zárak ----------------
def _open_lock(kind):
    path = f"{STATE_PATH}.{kind}"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)


def _try_lock(fd, shared=False):
    try:
        fcntl.flock(fd, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


@contextlib.contextmanager
def _locked():
    """Az állapotfájl zárja, legfeljebb LOCK_WAIT_S várakozással (utána TimeoutError)."""
    if fcntl is None:
        yield
        return
    fd = _open_lock("lock")
    try:
        until = time.monotonic() + LOCK_WAIT_S
        while not _try_lock(fd):
            if time.monotonic() >= until:
                raise TimeoutError("a hangerő-állapot foglalt")
            time.sleep(0.02)
        yield
    finally:
        os.close(fd)


def _take_hold():
    """A folyó halkítás jele (a _locked alatt hívandó); az os.close() engedi el."""
    if fcntl is None:
        return None
    fd = _open_lock("hold")
    if _try_lock(fd, shared=True):
        return fd
    os.close(fd)
    raise TimeoutError("a halkítás jele foglalt")


def _is_held():
    """Halkít-e éppen valaki (a _locked alatt hívandó)."""
    if fcntl is None:
        return False
    fd = _open_lock("hold")
    try:
        return not _try_lock(fd)
    finally:
        os.close(fd)


# ---------------- hangfolyamok (pactl) ----------------
def _pactl(*args):
    try:
        r = subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=PACTL_TIMEOUT_S,  # noqa: S603  # fix parancslista
                           env=dict(os.environ, LC_ALL="C"))
        return r.returncode, r.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def list_streams():
    """A szóló hangfolyamok (a bemondásé nélkül) sorszám szerint, vagy None, ha nem kérdezhető le."""
    rc, out = _pactl("-f", "json", "list", "sink-inputs")
    if rc != 0:
        return None
    try:
        data = json.loads(out or "[]")
    except ValueError:
        return None
    res = []
    for s in data if isinstance(data, list) else ():
        try:
            props = s.get("properties") or {}
            app = props.get("application.name")
            vol = [int(ch["value"]) for ch in s["volume"].values()]
            if app == SPEAKER_APP or not vol:
                continue
            key = next((f"{k}:{props[k]}" for k in KEY_PROPS if props.get(k)), f"index:{s['index']}")
            res.append({
                "idx": int(s["index"]),
                "key": key,
                "vol": vol,
                "android": app == ANDROID_APP,
                "app": str(app or ""),
                "pid": str(props.get("application.process.id") or ""),
                "binary": str(props.get("application.process.binary") or ""),
            })
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    return sorted(res, key=lambda st: st["idx"])


def _same_vol(a, b):
    if len(a) != len(b):
        a, b = [max(a)], [max(b)]
    return all(abs(x - y) <= VOL_TOL for x, y in zip(a, b, strict=True))


def _set_vol(stream, vol):
    """Hangerő beállítása csatornánként (eltérő csatornaszámnál a legnagyobb érték mindegyikre)."""
    vals = vol if len(vol) == len(stream["vol"]) and len(set(vol)) > 1 else [max(vol)]
    return _pactl("set-sink-input-volume", str(stream["idx"]), *map(str, vals))[0] == 0


# ---------------- a lemezre mentett eredeti hangerők ----------------
def _load_records():
    """A lehalkított hangfolyamok: {key, idx, orig, low, done}; done = mikor állt vissza (vagy None)."""
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            data = json.load(f)
        now = time.time()
        recs = [{"key": str(r["key"]), "idx": int(r["idx"]), "orig": [int(v) for v in r["orig"]],
                 "low": [int(v) for v in r["low"]], "done": r.get("done")} for r in data]
        return [r for r in recs if r["orig"] and r["low"]
                and (r["done"] is None or abs(now - r["done"]) <= DONE_KEEP_S)]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def _save_records(recs):
    """Egyedi tmp fájl + fsync + os.replace: áramszünet után is az eredeti hangerő olvasható."""
    fd, tmp = tempfile.mkstemp(prefix=".duck.", suffix=".tmp", dir=os.path.dirname(STATE_PATH))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(recs[-MAX_RECORDS:], f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, STATE_PATH)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _low_record(recs, stream):
    """Ha a hangfolyam mostani hangereje a mi lehalkított értékünk, az ahhoz tartozó bejegyzés."""
    hits = [r for r in recs if r["key"] == stream["key"] and _same_vol(r["low"], stream["vol"])]
    return next((r for r in hits if r["idx"] == stream["idx"]), hits[-1] if hits else None)


# ---------------- visszaállítás ----------------
def _restore_target(recs, stream):
    """(cél vagy None, a miénk-e): mire kell állítani a hangfolyamot; None = jó, ahogy van."""
    low = _low_record(recs, stream)
    own = next((r for r in recs if r["done"] is None and (r["key"], r["idx"]) == (stream["key"], stream["idx"])), None)
    ours = low is not None or own is not None
    orig = [FULL_VOL] * len(stream["vol"]) if stream["android"] else low["orig"] if low else own["orig"] if own else None
    if orig is None:
        return None, False
    if _same_vol(orig, stream["vol"]):
        # Függő bejegyzésnél a lehalkítás talán még úton van: biztosan az eredeti maradjon
        return (orig if own else None), ours
    if low is None and not stream["android"]:
        return None, ours                    # nem a mi értékünk: közben kézzel állították
    return orig, ours


def restore():
    """Halkítás nélküli állapot: minden általunk lehalkított app visszakapja az eredeti hangerejét (az
    újonnan született hangfolyama is), az Android 100%. Amihez most nincs hangfolyam, az a következő
    megjelenésekor áll vissza. Folyó halkítás alatt nem csinál semmit. Hamis, ha nem sikerült."""
    try:
        with _locked():
            if _is_held():
                return True
            streams = list_streams()
            if streams is None:
                return False
            if not streams:
                return True
            recs = _load_records()
            settled = {}                     # app -> minden hangfolyama rendben van-e
            for s in streams:
                target, ours = _restore_target(recs, s)
                ok = target is None or _set_vol(s, target)
                if ours or s["android"]:
                    settled[s["key"]] = settled.get(s["key"], True) and ok
            fresh = [r for r in recs if r["done"] is None and settled.get(r["key"])]
            if fresh:
                now = time.time()
                for r in fresh:
                    r["done"] = now
                _save_records(recs)
            return all(settled.values())
    except OSError as e:
        log.warning("A hangerő visszaállítása sikertelen: %s", e)
        return False


# ---------------- lehalkítás ----------------
class Ducking:
    """Egy folyó halkítás: begin() és end() között a többi hang a level százalékán szól."""

    def __init__(self, level):
        self.level = level
        self._active = False
        self._hold = None
        self._seen = set()                   # már kezelt hangfolyamok sorszáma

    def begin(self, only_new=False, skip=None):
        """only_new: ami most is szól, az marad, csak a később induló hang halkul.
        skip: predikátum(stream) -> bool; az illeszkedő hangfolyam érintetlen marad.
        Visszaadja a lehalkítottak számát."""
        try:
            with _locked():
                self._hold = _take_hold()
                self._active = True
                if only_new:
                    self._seen.update(s["idx"] for s in list_streams() or ())
                    return 0
                if skip is not None:
                    for s in list_streams() or ():
                        if skip(s):
                            self._seen.add(s["idx"])
                return self._duck_new()
        except OSError as e:
            log.warning("A lehalkítás sikertelen: %s", e)
            return 0

    def duck_new(self):
        """A közben indult hangfolyamok lehalkítása. A lehalkítottak száma."""
        try:
            with _locked():
                return self._duck_new() if self._active else 0
        except OSError as e:
            log.warning("A lehalkítás sikertelen: %s", e)
            return 0

    def _duck_new(self):
        streams = [s for s in list_streams() or () if s["idx"] not in self._seen]
        if not streams:
            return 0
        recs = _load_records()
        todo = []
        for s in streams:
            self._seen.add(s["idx"])
            known = _low_record(recs, s)
            orig = [FULL_VOL] * len(s["vol"]) if s["android"] else known["orig"] if known else s["vol"]
            low = [round(v * self.level / 100) for v in orig]
            if low == orig:
                continue
            recs = [r for r in recs if (r["key"], r["idx"]) != (s["key"], s["idx"])]
            recs.append({"key": s["key"], "idx": s["idx"], "orig": orig, "low": low, "done": None})
            todo.append((s, low))
        if todo:
            _save_records(recs)              # az eredeti érték előbb kerül lemezre
        return sum(_set_vol(s, low) for s, low in todo)

    def end(self):
        """Vége: a jel elengedése és visszaállítás (ha más még halkít, a végén az állít vissza)."""
        self._active = False
        if self._hold is not None:
            os.close(self._hold)
            self._hold = None
        for wait in (0.3, 0.3, 0):
            if restore():
                return
            time.sleep(wait)
