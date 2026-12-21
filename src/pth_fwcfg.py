#!/usr/bin/env python3
"""Pi5 Touch Home – a /boot/firmware/config.txt és cmdline.txt EGYETLEN közös
olvasó / ellenőrző / író logikája.

Használja: setup.sh, config.sh, pi5-touch-home-root (cfg_get / cfg_set / psu),
pi5-touch-home-check és settings.py.

Szekciók (Raspberry Pi 5 szemmel, óvatosan):
  - a fejléc előtti rész, az [all] és a [pi5] érvényes;
  - más modell-szűrő ([pi4], [cm4], [pi500], [none] …) után nem érvényes, amíg [all] nem jön;
  - egyéb feltételes szűrő ([tryboot], [HDMI:0], [gpio4=1] …) után nem számít biztosan
    érvényesnek, amíg [all] nem jön (az [all] minden szűrőt töröl).
  Egy kulcs érvényes értéke az érvényes sorok közül az utolsó.

Írás mindig így: zár (flock) → beolvasás → új tartalom → ellenőrzés →
mentés (.pi5-touch-home-orig egyszer, .pi5-touch-home-backup minden írás előtt) →
ideiglenes fájl + fsync → újraellenőrzés → atomi os.replace → sync → visszaolvasás.
Az usb_max_current_enable=1 sor SOHA nem tűnhet el: ha bármelyik ellenőrzés elbukik,
az eredeti fájl változatlan marad.

Parancssor:
  pth_fwcfg.py usb-status FILE        effective | ineffective | missing
  pth_fwcfg.py get FILE KEY           a KEY érvényes értéke (üres, ha nincs)
  pth_fwcfg.py set FILE KEY=VAL ...   érvényes érték beállítása (üres VAL = sor törlése)
  pth_fwcfg.py ensure-usb FILE        usb_max_current_enable=1 biztosítása (csak hozzáír)
  pth_fwcfg.py cmdline-add FILE TOKEN egy kapcsoló hozzáfűzése a cmdline.txt-hez
Kimenet íráskor: "changed" vagy "unchanged". Hiba: 2, rossz paraméter: 64.
"""
import os
import re
import sys
import tempfile

USB_KEY = "usb_max_current_enable"
ORIG_SUFFIX = ".pi5-touch-home-orig"
BACKUP_SUFFIX = ".pi5-touch-home-backup"
TMP_SUFFIX = ".pth-tmp"
LOCK_PATH = "/run/pi5-touch-home-fwcfg.lock"

KEY_RE = re.compile(r"^[A-Za-z0-9_]{1,64}$")
VAL_RE = re.compile(r"^[A-Za-z0-9_.,:/+-]{0,128}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_.,:/+=-]{1,128}$")
# Modell-szűrők: a [pi5] érvényes, a többi Pi 5-ön nem.
MODEL_FILTERS = {
    "pi0", "pi0w", "pi02", "pi1", "pi2", "pi3", "pi3+", "pi4", "pi400", "pi5", "pi500",
    "cm0", "cm1", "cm3", "cm3+", "cm4", "cm4s", "cm5", "none",
}


class FwCfgError(Exception):
    pass


# ---------------------------------------------------------------------------
# Elemzés
def _decode(data):
    return data.decode("utf-8", errors="surrogateescape")


def _encode(text):
    return text.encode("utf-8", errors="surrogateescape")


def _norm(line):
    """Sor tartalma sorvég, BOM, megjegyzés és szélső szóközök nélkül."""
    s = line.rstrip("\r\n").lstrip("﻿")
    s = s.split("#", 1)[0]
    return s.strip()


def _header(line):
    s = _norm(line)
    if len(s) >= 2 and s.startswith("[") and s.endswith("]"):
        return s[1:-1].strip().lower()
    return None


def _kv(line):
    s = _norm(line)
    if not s or s.startswith("[") or "=" not in s:
        return None, None
    k, v = s.split("=", 1)
    return k.strip(), v.strip()


def analyze(text):
    """Soronként: (sor, fejléc vagy None, érvényes-e Pi 5-ön)."""
    out = []
    model_ok, cond = True, False
    for line in text.splitlines(keepends=True):
        h = _header(line)
        if h is not None:
            if h == "all":
                model_ok, cond = True, False
            elif h in MODEL_FILTERS:
                model_ok = (h == "pi5")
            else:
                cond = True
            out.append((line, h, False))
        else:
            out.append((line, None, model_ok and not cond))
    return out


def effective_value(text, key):
    val = None
    for line, h, eff in analyze(text):
        if h is None and eff:
            k, v = _kv(line)
            if k == key:
                val = v
    return val


def usb_status(text):
    """effective: Pi 5-ön érvényes usb_max_current_enable=1;
    ineffective: szerepel, de nem érvényes (más szekció vagy későbbi felülírás);
    missing: egyáltalán nincs usb_max_current_enable=1 sor."""
    if effective_value(text, USB_KEY) == "1":
        return "effective"
    for line in text.splitlines():
        k, v = _kv(line)
        if k == USB_KEY and v == "1":
            return "ineffective"
    return "missing"


def usb_max_current_enabled(path):
    try:
        with open(path, "rb") as f:
            return usb_status(_decode(f.read())) == "effective"
    except OSError:
        return False


def _usb_lines(text):
    return sorted(_norm(ln) for ln in text.splitlines() if _kv(ln) == (USB_KEY, "1"))


def _eol(text):
    return "\r\n" if "\r\n" in text else "\n"


def _ends_in_all(text):
    """Igaz, ha nincs szekciófej, vagy az utolsó szekciófej [all]."""
    last = None
    for line in text.splitlines():
        h = _header(line)
        if h is not None:
            last = h
    return last is None or last == "all"


def _append_lines(text, lines):
    eol = _eol(text)
    if text and not text.endswith(("\n", "\r")):
        text += eol
    if not _ends_in_all(text):
        text += "[all]" + eol
    for ln in lines:
        text += ln + eol
    return text


# ---------------------------------------------------------------------------
# Átalakítások (tiszta függvények, tesztelhetők)
def apply_set(text, pairs):
    """pairs: [(key, value)]; üres value = a kulcs érvényes sorainak törlése."""
    for k, v in pairs:
        if not KEY_RE.match(k) or k == USB_KEY:
            raise FwCfgError("nem írható kulcs: %s" % k)
        if not VAL_RE.match(v):
            raise FwCfgError("rossz érték: %s=%s" % (k, v))
    if all((effective_value(text, k) or "") == v for k, v in pairs):
        return text
    rows = analyze(text)
    keep = [True] * len(rows)
    repl = {}
    to_append = []
    for k, v in pairs:
        idx = [i for i, (line, h, eff) in enumerate(rows) if h is None and eff and _kv(line)[0] == k]
        for i in idx:
            keep[i] = False
        if v != "":
            if idx:
                last = idx[-1]
                line = rows[last][0]
                end = "\r\n" if line.endswith("\r\n") else ("\n" if line.endswith("\n") else "")
                repl[last] = "%s=%s%s" % (k, v, end)
                keep[last] = True
            else:
                to_append.append("%s=%s" % (k, v))
    new = "".join(repl.get(i, rows[i][0]) for i in range(len(rows)) if keep[i])
    if to_append:
        new = _append_lines(new, to_append)
    return new


def apply_ensure_usb(text):
    if usb_status(text) == "effective":
        return text
    return _append_lines(text, [USB_KEY + "=1"])


def guard_usb(old, new):
    """Az usb_max_current_enable=1 védelme: egyetlen meglévő sor sem tűnhet el,
    és ha eddig érvényes volt, utána is az kell maradjon."""
    old_l, new_l = _usb_lines(old), _usb_lines(new)
    rest = list(new_l)
    for ln in old_l:
        if ln in rest:
            rest.remove(ln)
        else:
            raise FwCfgError("usb_max_current_enable=1 sor eltűnne – írás megtagadva")
    if usb_status(old) == "effective" and usb_status(new) != "effective":
        raise FwCfgError("usb_max_current_enable=1 érvénytelenné válna – írás megtagadva")


def cmdline_tokens(text):
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) > 1:
        raise FwCfgError("a cmdline.txt nem egysoros – nem módosítom")
    return lines[0].split() if lines else []


def apply_cmdline_add(text, token):
    if not TOKEN_RE.match(token):
        raise FwCfgError("rossz kapcsoló: %s" % token)
    toks = cmdline_tokens(text)
    if token in toks:
        return text
    body = text.rstrip("\r\n")
    end = text[len(body):]
    if not body.strip():
        raise FwCfgError("üres cmdline.txt – nem módosítom")
    return body + " " + token + end


# ---------------------------------------------------------------------------
# Biztonságos írás
class _Lock:
    def __init__(self, path=None):
        self.path = path or os.environ.get("PTH_FWCFG_LOCK") or LOCK_PATH
        self.fd = None

    def __enter__(self):
        import fcntl
        for p in (self.path, os.path.join(tempfile.gettempdir(), "pth-fwcfg-%d.lock" % os.getuid())):
            try:
                self.fd = os.open(p, os.O_RDWR | os.O_CREAT, 0o600)
                break
            except OSError:
                continue
        if self.fd is None:
            raise FwCfgError("a zárfájl nem hozható létre")
        fcntl.flock(self.fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, *a):
        import fcntl
        try:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
        finally:
            os.close(self.fd)


def _fsync_dir(d):
    try:
        fd = os.open(d, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass  # vfat könyvtár: nem minden kernel engedi
    finally:
        os.close(fd)


def _write_atomic(path, data, mode_from=None):
    tmp = path + TMP_SUFFIX
    try:
        os.unlink(tmp)
    except FileNotFoundError:
        pass
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if mode_from:
            try:
                os.chmod(tmp, os.stat(mode_from).st_mode & 0o7777)
            except OSError:
                pass
        with open(tmp, "rb") as f:
            if f.read() != data:
                raise FwCfgError("az ideiglenes fájl tartalma eltér")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _fsync_dir(os.path.dirname(os.path.abspath(path)) or ".")


def safe_rewrite(path, transform, check=None):
    """transform(old_text) → new_text. check(old, new) további ellenőrzés.
    Visszatér: True ha írt, False ha nem kellett."""
    with _Lock():
        try:
            with open(path, "rb") as f:
                old_b = f.read()
        except OSError as e:
            raise FwCfgError("nem olvasható: %s (%s)" % (path, e)) from e
        old = _decode(old_b)
        new = transform(old)
        if new == old:
            return False
        guard_usb(old, new)
        if check:
            check(old, new)
        new_b = _encode(new)
        # Mentés: az eredeti egyszer, az előző változat minden írás előtt
        if not os.path.exists(path + ORIG_SUFFIX):
            _write_atomic(path + ORIG_SUFFIX, old_b, mode_from=path)
        _write_atomic(path + BACKUP_SUFFIX, old_b, mode_from=path)
        # Csere, majd visszaolvasás; eltérésnél vissza az előző változatra
        _write_atomic(path, new_b, mode_from=path)
        os.sync()
        with open(path, "rb") as f:
            back = f.read()
        if back != new_b:
            _write_atomic(path, old_b, mode_from=path)
            os.sync()
            raise FwCfgError("visszaolvasási hiba – az előző változat visszaállítva")
        return True


def set_values(path, pairs):
    def check(old, new):
        for k, v in pairs:
            if (effective_value(new, k) or "") != v:
                raise FwCfgError("írási hiba: %s" % k)
    return safe_rewrite(path, lambda t: apply_set(t, pairs), check)


def ensure_usb(path):
    def check(old, new):
        if usb_status(new) != "effective":
            raise FwCfgError("usb_max_current_enable=1 nem lett érvényes")
    return safe_rewrite(path, apply_ensure_usb, check)


def cmdline_add(path, token):
    def check(old, new):
        if cmdline_tokens(new) != cmdline_tokens(old) + [token]:
            raise FwCfgError("cmdline.txt ellenőrzési hiba")
    return safe_rewrite(path, lambda t: apply_cmdline_add(t, token), check)


# ---------------------------------------------------------------------------
def _read(path):
    with open(path, "rb") as f:
        return _decode(f.read())


def main(argv):
    if len(argv) < 3:
        print(__doc__.strip().split("Parancssor:", 1)[1], file=sys.stderr)
        return 64
    cmd, path = argv[1], argv[2]
    try:
        if cmd == "usb-status" and len(argv) == 3:
            try:
                print(usb_status(_read(path)))
            except OSError:
                print("missing")
            return 0
        if cmd == "get" and len(argv) == 4:
            print(effective_value(_read(path), argv[3]) or "")
            return 0
        if cmd == "set" and len(argv) >= 4:
            pairs = []
            for spec in argv[3:]:
                if "=" not in spec:
                    return 64
                k, v = spec.split("=", 1)
                if not KEY_RE.match(k) or k == USB_KEY or not VAL_RE.match(v):
                    print("rossz paraméter: %s" % spec, file=sys.stderr)
                    return 64
                pairs.append((k, v))
            print("changed" if set_values(path, pairs) else "unchanged")
            return 0
        if cmd == "ensure-usb" and len(argv) == 3:
            print("changed" if ensure_usb(path) else "unchanged")
            return 0
        if cmd == "cmdline-add" and len(argv) == 4:
            if not TOKEN_RE.match(argv[3]):
                print("rossz kapcsoló", file=sys.stderr)
                return 64
            print("changed" if cmdline_add(path, argv[3]) else "unchanged")
            return 0
    except (FwCfgError, OSError) as e:
        print("pth_fwcfg: %s" % e, file=sys.stderr)
        return 2
    print("ismeretlen parancs vagy rossz paraméterszám", file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv))
