#!/usr/bin/env python3
"""Pi5 Touch Home – kivezetett csomagok levétele a már telepített gépekről.

A packages-retired.txt csomagjait nézi végig. Egy csomag csak akkor kerül le, ha mind igaz:
  - telepítve van, és nincs rögzítve (apt-mark hold);
  - egyetlen telepített csomag sem függ tőle és nem is ajánlja (a virtuális neveit sem);
  - igazolhatóan a mi telepítőnk tette fel (az apt naplója vagy a saját feljegyzésünk szerint);
  - semmi nem fut belőle;
  - az apt próbafutása szerint egyedül ő menne.
Minden más esetben fent marad, és a következő frissítés újra megnézi. Autoremove soha nincs.

Fent marad, mert nem állapítható meg, ki tette fel: ha az apt naplója már kiforgott (kb. egy év)
vagy törölték, és saját feljegyzés sincs róla; ha a rendszerképpel érkezett; ha dpkg-vel, kézzel került fel.

  retire_packages.py run|status [--retired FÁJL] [--packages FÁJL] [--record FÁJL]

A `run` (root) leveszi, a `status` csak kiírja, mi van még fent. A kilépési kód hibánál is 0:
a csomagkezelő baja nem akaszthatja meg a frissítést.
"""
import argparse
import glob
import gzip
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
RECORD = "/var/lib/pi5-touch-home/installed-packages"
APT_LOG_DIR = "/var/log/apt"
LOCK_WAIT_S = 60
# A setup.sh és a config.sh minden telepítése így kezdődik az apt naplójában
OUR_INSTALL = re.compile(r"^apt-get -o DPkg::Lock::Timeout=900 -y install(\s|$)")
LOCKED = re.compile(r"Could not get lock|Unable to acquire the dpkg|is locked by another process|Unable to lock")


def run(cmd, timeout=60):
    """(kilépési kód, kimenet); az apt angolul feleljen, és soha ne kérdezzen."""
    env = dict(os.environ, LC_ALL="C", LANG="C", LANGUAGE="C", DEBIAN_FRONTEND="noninteractive")
    try:
        r = subprocess.run(  # noqa: S603  # fix parancsok, csomagnév csak ellenőrzött mintával
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, errors="replace", timeout=timeout, env=env)
        return r.returncode, r.stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def read_list(path):
    """Csomagnevek egy listából (# után megjegyzés); a hiányzó fájl üres lista."""
    try:
        with open(path, encoding="utf-8") as f:
            names = [ln.split("#", 1)[0].strip() for ln in f]
    except OSError:
        return []
    return [n for n in names if re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", n)]


def dep_names(field):
    """Egy függőségi mező összes csomagneve; a „vagy” ágak mindegyike számít."""
    names = (re.split(r"[\s(:]", p.strip(), maxsplit=1)[0] for p in re.split(r"[,|]", field))
    return {n for n in names if n}


def parse_dpkg(out):
    """A `dpkg-query` sorai → {név: {"held", "needs", "provides"}}, csak a telepítettek."""
    pkgs = {}
    for ln in out.splitlines():
        cols = ln.split("\t")
        if len(cols) != 4:
            continue
        name, status, needs, provides = cols
        st = status.split()
        if not st or st[-1] in ("not-installed", "config-files"):
            continue
        p = pkgs.setdefault(name, {"held": False, "needs": set(), "provides": set()})
        p["held"] = p["held"] or st != ["install", "ok", "installed"]
        p["needs"] |= dep_names(needs)
        p["provides"] |= dep_names(provides)
    return pkgs


def users_of(pkg, pkgs):
    """A telepített csomagok, amelyek függnek tőle vagy ajánlják (név vagy virtuális név szerint)."""
    names = {pkg} | pkgs[pkg]["provides"]
    return sorted(n for n, p in pkgs.items() if n != pkg and names & p["needs"])


def parse_history(text):
    """Az apt history.log bejegyzései: {"date", "ours", "named", "installed", "removed"}."""
    entries = []
    for block in re.split(r"\n\s*\n", text):
        f = dict(ln.split(": ", 1) for ln in block.splitlines() if ": " in ln)
        if "Start-Date" not in f:
            continue
        cmd = f.get("Commandline", "")
        words = cmd.split()
        asked = {"install", "reinstall"} & set(words)

        def listed(*keys, f=f):
            return {m for k in keys for m in re.findall(r"(?:^|, )([a-z0-9][a-z0-9+.-]+)(?::\S+)? \(", f.get(k, ""))}
        entries.append({
            "date": f["Start-Date"],
            "ours": bool(OUR_INSTALL.match(cmd)),
            "named": {re.split(r"[:=/]", w, maxsplit=1)[0] for w in words} if asked else set(),
            "installed": listed("Install", "Reinstall"),
            "removed": listed("Remove", "Purge"),
        })
    return entries


def read_history(log_dir=APT_LOG_DIR):
    """Minden megmaradt napló (a tömörített régiek is), időrendben."""
    entries = []
    for path in glob.glob(os.path.join(log_dir, "history.log*")):
        try:
            with (gzip.open if path.endswith(".gz") else open)(path, "rt", encoding="utf-8", errors="replace") as f:
                entries += parse_history(f.read())
        except (OSError, EOFError) as e:
            print(f"  az apt naplója nem olvasható ({os.path.basename(path)}): {e}", file=sys.stderr)
    return sorted(entries, key=lambda e: e["date"])


def origin(pkg, history, recorded):
    """Ki tette fel: "ours" | "owner" | "unknown". Az utolsó rá vonatkozó bejegyzés dönt."""
    who = "ours" if pkg in recorded else "unknown"
    for e in history:
        if pkg in e["installed"]:
            who = "ours" if e["ours"] else "owner"
        elif pkg in e["removed"]:
            who = "unknown"
        elif pkg in e["named"] and not e["ours"]:
            who = "owner"       # név szerint kérte, pedig már fent volt
    return who


def simulated_changes(out):
    """Az `apt-get -s` tervezett lépései: [(művelet, csomag)]."""
    return re.findall(r"^(Remv|Purg|Inst|Conf) (\S+)", out, re.M)


def running_from(files, proc="/proc"):
    """Fut-e program a csomag fájljai közül (pl. egy élő bindfs csatolás)."""
    files = set(files)
    for exe in glob.glob(os.path.join(proc, "[0-9]*", "exe")):
        try:
            if os.readlink(exe).removesuffix(" (deleted)") in files:
                return True
        except OSError:
            continue        # közben kilépett, vagy másé
    return False


def installed_packages(runner):
    rc, out = runner(["dpkg-query", "-W", "-f",
                      "${Package}\t${Status}\t${Pre-Depends}, ${Depends}, ${Recommends}\t${Provides}\n"])
    return parse_dpkg(out) if rc == 0 else None


def verdict(pkg, pkgs, who, runner, proc="/proc"):
    """Miért marad fent; None, ha levehető."""
    if pkgs[pkg]["held"]:
        return "rögzítve van, vagy félbemaradt a telepítése"
    users = users_of(pkg, pkgs)
    if users:
        return "más csomag használja: " + ", ".join(users[:3]) + ("…" if len(users) > 3 else "")
    if who == "owner":
        return "nem a telepítőnk tette fel"
    if who == "unknown":
        return "nem állapítható meg, ki tette fel"
    rc, out = runner(["dpkg-query", "-L", pkg])
    if rc != 0:
        return "a fájllistája nem olvasható"
    if running_from(out.splitlines(), proc):
        return "éppen fut belőle valami"
    rc, out = runner(["apt-get", "-s", "--no-auto-remove", "remove", pkg])
    if rc != 0:
        return "az apt próbafutása hibát adott"
    if simulated_changes(out) != [("Remv", pkg)]:
        return "az eltávolítása mást is érintene"
    return None


def forget(record, pkg):
    """A levett csomag kikerül a saját feljegyzésből: ha a gazda később felteszi, az már az övé."""
    try:
        with open(record, encoding="utf-8") as f:
            old = f.readlines()
        new = [ln for ln in old if ln.strip() != pkg]
        if new != old:
            with open(record + ".new", "w", encoding="utf-8") as f:
                f.writelines(new)
            os.replace(record + ".new", record)
    except FileNotFoundError:
        pass
    except OSError as e:
        print(f"  a feljegyzés nem írható: {e}", file=sys.stderr)


def process(retired, wanted, record, change, runner=run, log_dir=APT_LOG_DIR, proc="/proc"):
    """[(csomag, "removed" | "kept" | "removable" | "failed", ok)]; ami nincs fent, arról nincs sor."""
    retired = [p for p in retired if p not in wanted]
    pkgs = installed_packages(runner)
    if pkgs is None:
        return [("*", "failed", "a telepített csomagok listája nem olvasható")]
    if not any(p in pkgs for p in retired):
        return []
    history, recorded = read_history(log_dir), set(read_list(record))
    res = []
    for pkg in retired:
        if pkg not in pkgs:
            continue
        why = verdict(pkg, pkgs, origin(pkg, history, recorded), runner, proc)
        if why:
            res.append((pkg, "kept", why))
            continue
        if not change:
            res.append((pkg, "removable", "a következő frissítés leveszi"))
            continue
        rc, out = runner(["apt-get", "-o", f"DPkg::Lock::Timeout={LOCK_WAIT_S}", "-y", "--no-auto-remove",
                          "remove", pkg], 600)
        now = installed_packages(runner)
        if now is not None and pkg not in now:
            pkgs = now
            forget(record, pkg)
            res.append((pkg, "removed", "levéve"))
        else:
            why = "a csomagkezelő foglalt" if LOCKED.search(out) else f"a csomagkezelő hibát adott (kód: {rc})"
            res.append((pkg, "failed", why + ", a következő frissítés újra próbálja"))
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description="Kivezetett csomagok levétele")
    ap.add_argument("action", choices=("run", "status"))
    ap.add_argument("--retired", default=os.path.join(HERE, "packages-retired.txt"))
    ap.add_argument("--packages", default=os.path.join(HERE, "packages.txt"))
    ap.add_argument("--record", default=RECORD)
    a = ap.parse_args(argv)
    for pkg, _what, why in process(read_list(a.retired), read_list(a.packages), a.record, a.action == "run"):
        print(f"{pkg}: {why}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
