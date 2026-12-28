"""Közös segédek a Pi nélkül futtatható unittest csomaghoz (tests/unit/).

Futtatás a tároló gyökeréből (Linuxon és Windowson is):
    python3 -m unittest discover -s tests/unit -v
A GTK-t importáló modulokból (launcher.py, services_ui.py) a tesztelt függvényeket
a forrásból, AST-vel emeljük ki, így a teszt GTK / Wayland nélkül is fut.
A root segéd (bash) tesztjei Linuxon a rendszer bash-ével, Windowson a Git Bash-sel
futnak; ha egyik sincs, kihagyódnak (skip).
"""
import ast
import atexit
import os
import re
import shutil
import signal
import site
import subprocess
import sys
import tempfile
import unittest



def _isolate_home():
    """A tesztek saját, ideiglenes HOME és XDG_RUNTIME_DIR mappát kapnak.

    A napló, a hibanapló és a beállítások útvonala a HOME-ból jön, a futó billentyűzet és sáv
    jelzőfájljai az XDG_RUNTIME_DIR-ben vannak: így a Pi-n futtatott teszt nem ír a valódi
    eseménynaplóba, és nem szól a futó felületnek. A projekt moduljai importkor olvassák,
    ezért minden tesztfájl ezt a modult tölti be elsőként.
    """
    if os.environ.get("PTH_UNIT_HOME"):
        return
    real = os.path.expanduser("~")
    os.environ.setdefault("PYTHONUSERBASE", site.getuserbase())
    if os.path.isfile(os.path.join(real, ".gitconfig")):
        os.environ.setdefault("GIT_CONFIG_GLOBAL", os.path.join(real, ".gitconfig"))
    tmp = tempfile.mkdtemp(prefix="pth-unit-home-")
    atexit.register(shutil.rmtree, tmp, ignore_errors=True)
    run = os.path.join(tmp, "run")
    os.makedirs(run, mode=0o700)
    os.environ.update(HOME=tmp, XDG_RUNTIME_DIR=run, PTH_UNIT_HOME=tmp)
    os.environ.pop("PTH_ERROR_LOG", None)      # a próbaindító adja; itt az ideiglenes HOME a helye
    if os.name == "nt":
        os.environ["USERPROFILE"] = tmp      # itt ebből jön a ~


_isolate_home()
# a modulok mindig a próbált forrásból jöjjenek, akkor is, ha a gépre telepítve van egy másik változat
os.environ.setdefault("PTH_APP_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))

def _windows_stand_ins():
    """Néhány POSIX-név, amit a projekt moduljai már betöltéskor olvasnak.

    Egy helyen, minden teszt előtt: így a fájlok önmagukban is lefutnak, és nem múlik a
    betöltési sorrenden, hogy melyik teszt pótolta őket.
    """
    if os.name != "nt":
        return
    os.getuid = os.geteuid = lambda: 1000
    signal.SIGKILL = signal.SIGTERM
    real_kill = os.kill

    def kill(pid, sig):
        # A 0-s jel („él-e?”) Windowson valódi Ctrl+C az egész konzolnak, és más tesztet is megöl
        if sig != 0:
            real_kill(pid, sig)
        elif pid not in (os.getpid(), os.getppid()):
            raise ProcessLookupError(pid)

    os.kill = kill


_windows_stand_ins()

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
SRC = os.path.join(REPO, "src")
if not os.path.isdir(SRC):              # homokozó a Pi-n: tests/unit mellett src/
    REPO = os.path.abspath(os.path.join(HERE, ".."))
    SRC = os.path.join(REPO, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)
ROOT_HELPER = os.path.join(SRC, "pi5-touch-home-root")


def load_defs(filename, names, extra=None):
    """A SRC/filename felső szintű definíciói közül a `names`-ben felsoroltak
    (függvény, osztály, értékadás) végrehajtva egy új névtérben. A fájl standard
    könyvtári importjai is lefutnak (a gi / GTK és a projekt saját moduljai nem:
    ezeket az `extra` szótárban kell átadni)."""
    path = os.path.join(SRC, filename)
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read(), path)
    ns = {"__name__": "pth_extract_" + filename.replace(".", "_"), "__file__": path}
    ns.update(extra or {})
    wanted = set(names)
    body = []
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            top = [m.split(".")[0] for m in mods]
            # gi (GTK) soha; a projekt saját moduljait a teszt adja (extra), ne fusson a mellékhatásuk
            if any(t == "gi" or os.path.exists(os.path.join(SRC, t + ".py")) for t in top):
                continue
            try:
                exec(compile(ast.Module([node], []), path, "exec"), ns)  # noqa: S102
            except ImportError:
                pass
            continue
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in wanted:
            body.append(node)
        elif isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id in wanted for t in node.targets):
            body.append(node)
    found = {n.name for n in body if not isinstance(n, ast.Assign)}
    found |= {t.id for n in body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
    missing = wanted - found
    if missing:
        raise LookupError(f"{filename}: nem található: {', '.join(sorted(missing))}")
    exec(compile(ast.Module(body, []), path, "exec"), ns)  # noqa: S102
    return ns


def _can_symlink():
    with tempfile.TemporaryDirectory() as d:
        try:
            os.symlink(d, os.path.join(d, "l"))
        except (OSError, NotImplementedError):
            return False
    return True


# Ami csak Linuxon futhat, indoklással marad ki
CAN_SYMLINK = _can_symlink()
NO_SYMLINK = "a symlink Windowson rendszergazdai jogot kér"
needs_symlink = unittest.skipUnless(CAN_SYMLINK, NO_SYMLINK)


def posix_only(reason):
    return unittest.skipUnless(os.name == "posix", f"csak Linuxon: {reason}")


def assert_mode(case, path, mode):
    """Fájljogosultság; a Windows nem tárol ilyet, ott a teszt többi része számít."""
    if os.name == "posix":
        case.assertEqual(os.stat(path).st_mode & 0o7777, mode)


_BASH = None


def find_bash():
    """Használható bash (Linux: rendszer; Windows: Git Bash) vagy None."""
    global _BASH
    if _BASH is not None:
        return _BASH or None
    cands = []
    if os.name == "nt":
        git = shutil.which("git")
        if git:   # …\Git\cmd\git.exe → …\Git\bin\bash.exe
            base = os.path.dirname(os.path.dirname(git))
            cands += [os.path.join(base, "bin", "bash.exe"), os.path.join(base, "usr", "bin", "bash.exe")]
        cands += [r"C:\Program Files\Git\bin\bash.exe"]
    else:
        cands += [shutil.which("bash") or "/bin/bash"]
    for b in cands:
        if b and os.path.isfile(b):
            try:
                r = subprocess.run([b, "-c", "echo ok"], capture_output=True, text=True, timeout=20)
            except (OSError, subprocess.TimeoutExpired):
                continue
            if r.returncode == 0 and r.stdout.strip() == "ok":
                _BASH = b
                return b
    _BASH = ""
    return None


def posix(path):
    """Windows útvonal Git Bash-alakra (C:\\x → /c/x); Linuxon változatlan."""
    if os.name != "nt":
        return path
    p = path.replace("\\", "/")
    m = re.match(r"^([A-Za-z]):/(.*)$", p)
    return f"/{m.group(1).lower()}/{m.group(2)}" if m else p


# U-01: RootSandbox a szkript MÁSOLATÁBAN cseréli ki a PATH és zoneinfo útvonalakat,
# és mock runuser/smbpasswd binárist tesz self.bin-be, így EUID=0 alatt is izolált.
EUID0_SANDBOX_BLOCKED = False


def needs_nonroot_sandbox(obj):
    return obj


class RootSandbox:
    """A root segéd másolata ideiglenes mappában, a rendszerútvonalak homokozóra cserélve.

    subs: {sorkezdő változónév: új érték} (pl. {"STATE": "/tmp/x"}) és
    raw: [(régi szöveg, új szöveg)] egyszerű cserék. A bin/ mappába tett hamis
    programok (és egy python3 burkoló) EUID=0 alatt is a PATH elejére kerülnek.
    Az éles pi5-touch-home-root fix PATH-ját és környezettörlését SOHA nem módosítjuk."""

    def __init__(self, subs=None, raw=None):
        self.bash = find_bash()
        self.dir = tempfile.mkdtemp(prefix="pth-unit-root-")
        self.bin = os.path.join(self.dir, "bin")
        self.zoneinfo = os.path.join(self.dir, "zoneinfo")
        os.makedirs(self.bin)
        for tz in ("Europe/Budapest", "UTC", "Etc/GMT+1", "America/Argentina/Buenos_Aires"):
            tzp = os.path.join(self.zoneinfo, tz)
            os.makedirs(os.path.dirname(tzp), exist_ok=True)
            with open(tzp, "wb") as f:
                f.write(b"TZif2")
        with open(ROOT_HELPER, encoding="utf-8") as f:
            text = f.read()
        # Másolatban: EUID=0 esetén is a homokozó bin/ mappája maradjon elöl
        text = text.replace(
            "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            f'PATH="{posix(self.bin)}:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"',
            1,
        )
        # Másolatban: izolált zoneinfo
        text = text.replace("/usr/share/zoneinfo", posix(self.zoneinfo))
        for var, val in (subs or {}).items():
            text, n = re.subn(rf"(?m)^{re.escape(var)}=.*$", f"{var}={val}", text, count=1)
            if n != 1:
                raise LookupError(f"a root segédben nincs {var}= sor")
        for old, new in raw or []:
            if old not in text:
                raise LookupError(f"a root segédben nincs: {old}")
            text = text.replace(old, new)
        self.script = os.path.join(self.dir, "rt")
        with open(self.script, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        # python3 → az éppen futó értelmező (Windowson a python3 név nem mindig létezik);
        # a root segéd törli a PYTHON* változókat, az UTF-8 kimenetet ezért a burkoló kéri
        self.add_bin("python3",
                     f'#!/bin/sh\nPYTHONUTF8=1 exec "{sys.executable.replace(chr(92), "/")}" "$@"\n')
        # Alap mock runuser / smbpasswd (a tesztek felülírhatják saját add_bin hívással)
        self.add_bin("runuser", """#!/bin/sh
while [ "$#" -gt 0 ]; do
    case "$1" in
        -u) shift 2 ;;
        --) shift; break ;;
        *) break ;;
    esac
done
exec "$@"
""")
        self.add_bin("smbpasswd", "#!/bin/sh\ncat >/dev/null 2>&1 || true\nexit 0\n")

    def path(self, *parts):
        return os.path.join(self.dir, *parts)

    def add_bin(self, name, script):
        p = os.path.join(self.bin, name)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(script)
        os.chmod(p, 0o755)
        return p

    def run(self, *args, stdin="", env=None, timeout=60):
        e = dict(os.environ)
        for k in list(e):
            if k.startswith(("PTH_", "SUDO_")):
                del e[k]
        e["PATH"] = self.bin + os.pathsep + e.get("PATH", "")
        e.update(env or {})
        r = subprocess.run([self.bash, posix(self.script), *args], input=stdin, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", env=e, timeout=timeout)
        return r.returncode, r.stdout, r.stderr

    def cleanup(self):
        shutil.rmtree(self.dir, ignore_errors=True)
